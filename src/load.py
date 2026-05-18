"""
Warehouse load pipeline - thin orchestrator that delegates to SQLMesh.

Phase 8 (SQLMesh restoration) collapsed the ~800-line inline-SQL load block
that Phase 2 introduced.  All SQL transformation lineage now lives in
src/sqlmesh_project/models/.  src.run_sqlmesh.run_sqlmesh_transform is the
real engine; this module preserves the public load_period() API (and CLI)
so callers (UI, tests) do not move.

The MappingSpec registry + SCD diff helpers remain here because
warehouse.apply_mapping_diff and warehouse.preview_mapping_diff import them.

Polars is used for the mapping diff (faster joins, no iterrows on the
33k-row item_cost mapping).  Pandas is not imported here anymore.

CLI
---
    python -m src.load <YYYY-MM> [--config PATH] [--no-update-mappings] [--dry-run]
"""
from __future__ import annotations

import argparse
import hashlib
import logging
import math
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import polars as pl

from src.config import PipelineConfig, load_config

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Mapping registry - shared with warehouse.apply_mapping_diff / preview_mapping_diff.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MappingSpec:
    table: str
    filename: str
    business_keys: tuple[str, ...]
    attr_cols: tuple[str, ...]
    col_renames: dict[str, str] = field(default_factory=dict)


_MAPPING_REGISTRY: tuple[MappingSpec, ...] = (
    MappingSpec(
        table="dim_customer_mapping",
        filename="customer_mapping.xlsx",
        business_keys=("customer_code",),
        attr_cols=("customer_name", "region", "segment", "sales_rep", "active"),
    ),
    MappingSpec(
        table="dim_item_mapping",
        filename="item_mapping.xlsx",
        business_keys=("item_code",),
        attr_cols=("item_name", "product_family", "product_line", "unit_of_measure", "standard_cost"),
    ),
    MappingSpec(
        table="dim_account_mapping",
        filename="account_mapping.xlsx",
        business_keys=("account_code",),
        attr_cols=("account_name", "category", "subcategory", "reporting_line", "active"),
    ),
    MappingSpec(
        table="dim_item_cost",
        filename="item_cost_lookup.xlsx",
        business_keys=("warehouse_code", "item_number"),
        attr_cols=(
            "consol_usd_dm_unit",
            "consol_usd_dl_unit",
            "consol_usd_burden_unit",
            "tor_landing_unit",
            "tor_total_unit",
        ),
    ),
    MappingSpec(
        table="dim_item_group_mapping",
        filename="ItemGroupMapping.xlsx",
        business_keys=("pc", "pg"),
        attr_cols=("item_group",),
        col_renames={"itemgroup": "item_group"},
    ),
    MappingSpec(
        table="dim_billto_exclude",
        filename="BillToExclude.xlsx",
        business_keys=("domain", "bill_to_exclude"),
        attr_cols=(),
    ),
    MappingSpec(
        table="dim_cust_type_mapping",
        filename="CustTypeMapping.xlsx",
        business_keys=("cust_type",),
        attr_cols=("channel",),
    ),
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _period_minus_one_month(period: str) -> str:
    year, month = period.split("-")
    y, m = int(year), int(month)
    m -= 1
    if m == 0:
        m, y = 12, y - 1
    return f"{y:04d}-{m:02d}"


def _sanitize_col(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", str(name).strip().lower())
    s = re.sub(r"_+", "_", s).strip("_")
    if not s:
        s = "col"
    if s[0].isdigit():
        s = f"col_{s}"
    return s


def _normalise_cols(df: pl.DataFrame) -> pl.DataFrame:
    """Snake-case and dedupe column names; safe for arbitrary Excel headers."""
    rename_map: dict[str, str] = {}
    seen: dict[str, int] = {}
    for col in df.columns:
        base = _sanitize_col(col)
        idx = seen.get(base, 0)
        alias = base if idx == 0 else f"{base}_{idx + 1}"
        seen[base] = idx + 1
        rename_map[col] = alias
    return df.rename(rename_map)


def _read_mapping_xlsx(
    path: Path,
    col_renames: dict[str, str] | None = None,
) -> pl.DataFrame:
    """Read a mapping xlsx, normalise columns, strip strings.  Returns polars."""
    df = pl.read_excel(path)
    df = _normalise_cols(df)
    if col_renames:
        df = df.rename({k: v for k, v in col_renames.items() if k in df.columns})
    # Strip whitespace from string-typed columns.
    string_cols = [c for c, dt in df.schema.items() if dt == pl.Utf8]
    if string_cols:
        df = df.with_columns([pl.col(c).str.strip_chars() for c in string_cols])
    return df


def _is_null(v: Any) -> bool:
    """Pandas-free isna for python scalars from DuckDB / polars rows."""
    if v is None:
        return True
    if isinstance(v, float) and math.isnan(v):
        return True
    return False


def _py_value(v: Any) -> Any:
    return None if _is_null(v) else v


def _values_equal(a: Any, b: Any) -> bool:
    """Numeric-tolerant string-trimmed equality used by the SCD diff."""
    a_null, b_null = _is_null(a), _is_null(b)
    if a_null and b_null:
        return True
    if a_null or b_null:
        return False
    try:
        if abs(float(a) - float(b)) < 1e-9:
            return True
    except (TypeError, ValueError):
        pass
    return str(a).strip() == str(b).strip()


# ---------------------------------------------------------------------------
# SCD diff
# ---------------------------------------------------------------------------

@dataclass
class ScdDiffStats:
    table: str
    inserted: int = 0
    updated_attrs: int = 0
    closed_missing: int = 0
    in_place_updated: int = 0
    noop: int = 0


def _prepare_source_frame(
    src: pl.DataFrame,
    spec: MappingSpec,
) -> pl.DataFrame:
    """Apply: backfill missing cols, project to expected, drop empty keys, dedupe."""
    expected_cols = list(spec.business_keys) + list(spec.attr_cols)
    missing = [c for c in expected_cols if c not in src.columns]
    if missing:
        logger.warning(
            "SCD: %s - source missing columns %s; filling NULL",
            spec.table, missing,
        )
        src = src.with_columns([pl.lit(None).alias(c) for c in missing])
    src = src.select(expected_cols)
    # Drop rows where any business key is null or empty-string.
    bk_filter = pl.lit(True)
    for bk in spec.business_keys:
        col = pl.col(bk)
        bk_filter = bk_filter & col.is_not_null() & (col.cast(pl.Utf8).str.strip_chars() != "")
    src = src.filter(bk_filter)
    src = src.unique(subset=list(spec.business_keys), keep="first")
    return src


def _row_to_keytuple(row: dict, keys: tuple[str, ...]) -> tuple:
    return tuple("" if _is_null(row[bk]) else str(row[bk]) for bk in keys)


def _apply_scd_diff(
    conn,
    spec: MappingSpec,
    period: str,
    mappings_dir: Path,
) -> ScdDiffStats:
    """SCD-2 diff applied via polars joins.  Same semantics as the pandas
    version: open dim rows compared against the current Excel by business
    keys; new keys inserted, missing keys soft-closed, changed keys either
    in-place updated (when valid_from already equals @period) or
    close+insert.
    """
    stats = ScdDiffStats(table=spec.table)
    src_path = mappings_dir / spec.filename
    if not src_path.exists():
        logger.info("SCD: %s - source file not present, skipping (%s)", spec.table, src_path)
        return stats

    sha = _sha256_file(src_path)
    src = _read_mapping_xlsx(src_path, col_renames=spec.col_renames)
    src = _prepare_source_frame(src, spec)

    prev_period = _period_minus_one_month(period)

    bk_cols_csv = ", ".join(spec.business_keys)
    attr_cols_csv = ", ".join(spec.attr_cols) if spec.attr_cols else ""
    select_cols = bk_cols_csv + (", " + attr_cols_csv if attr_cols_csv else "") + ", valid_from_period"
    open_rows = conn.execute(
        f"SELECT {select_cols} FROM {spec.table} WHERE valid_to_period IS NULL"
    ).pl()

    # Materialise as dicts keyed by the business-key tuple; faster than
    # repeated polars filters for the iterative comparison loop.
    open_by_key: dict[tuple, dict] = {}
    for row in open_rows.iter_rows(named=True):
        key = _row_to_keytuple(row, spec.business_keys)
        open_by_key[key] = {
            **{c: row[c] for c in spec.attr_cols},
            "valid_from_period": row["valid_from_period"],
        }

    src_by_key: dict[tuple, dict] = {}
    for row in src.iter_rows(named=True):
        key = _row_to_keytuple(row, spec.business_keys)
        src_by_key[key] = {c: row[c] for c in spec.attr_cols}

    new_keys = set(src_by_key) - set(open_by_key)
    removed_keys = set(open_by_key) - set(src_by_key)
    common_keys = set(src_by_key) & set(open_by_key)

    # Close removed keys.
    for k in removed_keys:
        where = " AND ".join(f"{bk} = ?" for bk in spec.business_keys)
        conn.execute(
            f"UPDATE {spec.table} SET valid_to_period = ? WHERE valid_to_period IS NULL AND {where}",
            [prev_period, *k],
        )
        stats.closed_missing += 1

    rows_to_insert: list[dict] = []

    # Process common keys: same-period in-place update vs close+insert.
    for k in common_keys:
        existing = open_by_key[k]
        new_vals = src_by_key[k]
        if all(_values_equal(existing.get(c), new_vals.get(c)) for c in spec.attr_cols):
            stats.noop += 1
            continue
        if str(existing.get("valid_from_period")) == period:
            sets = ", ".join(f"{c} = ?" for c in spec.attr_cols) if spec.attr_cols else ""
            set_clause = ", ".join(filter(None, [sets, "source_sha256 = ?"]))
            params: list[Any] = [_py_value(new_vals.get(c)) for c in spec.attr_cols]
            params.append(sha)
            where = " AND ".join(f"{bk} = ?" for bk in spec.business_keys)
            params.extend(k)
            conn.execute(
                f"UPDATE {spec.table} SET {set_clause} WHERE valid_to_period IS NULL AND {where}",
                params,
            )
            stats.in_place_updated += 1
        else:
            where = " AND ".join(f"{bk} = ?" for bk in spec.business_keys)
            conn.execute(
                f"UPDATE {spec.table} SET valid_to_period = ? WHERE valid_to_period IS NULL AND {where}",
                [prev_period, *k],
            )
            new_row = dict(zip(spec.business_keys, k))
            for c in spec.attr_cols:
                new_row[c] = _py_value(new_vals.get(c))
            new_row["valid_from_period"] = period
            new_row["valid_to_period"] = None
            new_row["source_sha256"] = sha
            rows_to_insert.append(new_row)
            stats.updated_attrs += 1

    # Insert new keys.
    for k in new_keys:
        new_vals = src_by_key[k]
        new_row = dict(zip(spec.business_keys, k))
        for c in spec.attr_cols:
            new_row[c] = _py_value(new_vals.get(c))
        new_row["valid_from_period"] = period
        new_row["valid_to_period"] = None
        new_row["source_sha256"] = sha
        rows_to_insert.append(new_row)
        stats.inserted += 1

    if rows_to_insert:
        cols = list(spec.business_keys) + list(spec.attr_cols) + [
            "valid_from_period", "valid_to_period", "source_sha256",
        ]
        placeholders = ", ".join(["?"] * len(cols))
        col_csv = ", ".join(cols)
        insert_sql = f"INSERT INTO {spec.table} ({col_csv}) VALUES ({placeholders})"
        for row in rows_to_insert:
            conn.execute(insert_sql, [row[c] for c in cols])

    logger.info(
        "SCD %s: inserted=%d changed=%d closed_missing=%d in_place=%d noop=%d",
        spec.table, stats.inserted, stats.updated_attrs, stats.closed_missing,
        stats.in_place_updated, stats.noop,
    )
    return stats


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

@dataclass
class LoadResult:
    run_id: str
    period: str
    rows_inserted: dict[str, int] = field(default_factory=dict)
    rows_deleted: dict[str, int] = field(default_factory=dict)
    scd_stats: list[ScdDiffStats] = field(default_factory=list)
    affected_periods: set[str] = field(default_factory=set)
    sha256_inputs: dict[str, str] = field(default_factory=dict)


def load_period(
    period: str,
    config: PipelineConfig | dict,
    *,
    update_mappings: bool = True,
    dry_run: bool = False,
) -> LoadResult:
    """Load a single reporting period into the warehouse via SQLMesh.

    Public signature unchanged from Phase 2-3 so callers (UI, tests) do not move.
    Internally this delegates to src.run_sqlmesh.run_sqlmesh_transform.
    """
    # Lazy import to break a potential circular dependency at module load time.
    from src.run_sqlmesh import run_sqlmesh_transform

    sm_result = run_sqlmesh_transform(
        period, config,
        update_mappings=update_mappings,
        dry_run=dry_run,
    )

    out = LoadResult(run_id=sm_result.run_id, period=sm_result.period)
    out.rows_inserted = dict(sm_result.rows_inserted)
    out.rows_deleted = dict(sm_result.rows_deleted)
    out.scd_stats = list(sm_result.scd_stats)
    out.affected_periods = set(sm_result.affected_periods)
    out.sha256_inputs = dict(sm_result.sha256_inputs)
    return out


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m src.load")
    parser.add_argument("period", help="YYYY-MM")
    parser.add_argument("--config", default="config/settings.xlsx")
    parser.add_argument("--no-update-mappings", action="store_true",
                        help="Skip SCD diff for mappings")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=args.log_level,
        format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
    )

    cfg = load_config(args.config, report_month=args.period)
    result = load_period(
        args.period, cfg,
        update_mappings=not args.no_update_mappings,
        dry_run=args.dry_run,
    )

    print(f"\nload_period {args.period} - run_id={result.run_id}")
    print("rows_inserted:")
    for tbl, n in result.rows_inserted.items():
        print(f"  {tbl:<40s} {n:>10}")
    print(f"affected_periods: {sorted(result.affected_periods)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
