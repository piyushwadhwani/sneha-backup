"""
Warehouse load pipeline - thin orchestrator that delegates to SQLMesh.

Phase 8 (SQLMesh restoration) collapsed the ~800-line inline-SQL load block
that Phase 2 introduced.  All SQL transformation lineage now lives in
src/sqlmesh_project/models/.  src.run_sqlmesh.run_sqlmesh_transform is the
real engine; this module preserves the public load_period() API (and CLI)
so callers (UI, tests) do not move.

The MappingSpec registry + _apply_scd_diff helper remain here because
warehouse.apply_mapping_diff and warehouse.preview_mapping_diff import them.

CLI
---
    python -m src.load <YYYY-MM> [--config PATH] [--no-update-mappings] [--dry-run]
"""
from __future__ import annotations

import argparse
import hashlib
import logging
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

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
# Helpers used by SCD diff + diff preview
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


def _normalise_cols_pandas(df: pd.DataFrame) -> pd.DataFrame:
    def _sanitize(name: str) -> str:
        s = re.sub(r"[^A-Za-z0-9]+", "_", str(name).strip().lower())
        s = re.sub(r"_+", "_", s).strip("_")
        if not s:
            s = "col"
        if s[0].isdigit():
            s = f"col_{s}"
        return s

    rename_map: dict[str, str] = {}
    seen: dict[str, int] = {}
    for col in df.columns:
        base = _sanitize(col)
        idx = seen.get(base, 0)
        alias = base if idx == 0 else f"{base}_{idx + 1}"
        seen[base] = idx + 1
        rename_map[col] = alias
    return df.rename(columns=rename_map)


def _read_mapping_xlsx(path: Path, col_renames: dict[str, str] | None = None) -> pd.DataFrame:
    df = pd.read_excel(path)
    df = _normalise_cols_pandas(df)
    if col_renames:
        df = df.rename(columns=col_renames)
    for col in df.columns:
        if df[col].dtype == object:
            df[col] = df[col].map(lambda v: v.strip() if isinstance(v, str) else v)
    return df


def _py_value(v: Any) -> Any:
    try:
        if v is None or pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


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


def _apply_scd_diff(
    conn,
    spec: MappingSpec,
    period: str,
    mappings_dir: Path,
) -> ScdDiffStats:
    """Apply SCD-2 diff for a single mapping.  See the spec in the original
    Phase 2 module - rules unchanged.
    """
    stats = ScdDiffStats(table=spec.table)
    src_path = mappings_dir / spec.filename
    if not src_path.exists():
        logger.info("SCD: %s - source file not present, skipping (%s)", spec.table, src_path)
        return stats

    sha = _sha256_file(src_path)
    src = _read_mapping_xlsx(src_path, col_renames=spec.col_renames)

    expected_cols = list(spec.business_keys) + list(spec.attr_cols)
    missing = [c for c in expected_cols if c not in src.columns]
    if missing:
        logger.warning("SCD: %s - source missing columns %s; filling NULL", spec.table, missing)
        for c in missing:
            src[c] = None
    src = src[expected_cols].copy()

    for bk in spec.business_keys:
        src = src[src[bk].notna() & (src[bk].astype(str).str.strip() != "")]
    src = src.drop_duplicates(subset=list(spec.business_keys), keep="first")

    prev_period = _period_minus_one_month(period)

    bk_cols_csv = ", ".join(spec.business_keys)
    attr_cols_csv = ", ".join(spec.attr_cols) if spec.attr_cols else ""
    select_cols = bk_cols_csv + (", " + attr_cols_csv if attr_cols_csv else "") + ", valid_from_period"
    open_rows = conn.execute(
        f"SELECT {select_cols} FROM {spec.table} WHERE valid_to_period IS NULL"
    ).fetchdf()

    def _key_tuple(row: pd.Series) -> tuple:
        return tuple("" if pd.isna(row[bk]) else str(row[bk]) for bk in spec.business_keys)

    open_by_key: dict[tuple, dict] = {}
    for _, row in open_rows.iterrows():
        open_by_key[_key_tuple(row)] = {
            **{c: row[c] for c in spec.attr_cols},
            "valid_from_period": row["valid_from_period"],
        }

    src_by_key: dict[tuple, dict] = {}
    for _, row in src.iterrows():
        src_by_key[_key_tuple(row)] = {c: row[c] for c in spec.attr_cols}

    new_keys = set(src_by_key) - set(open_by_key)
    removed_keys = set(open_by_key) - set(src_by_key)
    common_keys = set(src_by_key) & set(open_by_key)

    def _vals_equal(a: dict, b: dict) -> bool:
        for c in spec.attr_cols:
            av, bv = a.get(c), b.get(c)
            if pd.isna(av) and pd.isna(bv):
                continue
            if pd.isna(av) or pd.isna(bv):
                return False
            try:
                if abs(float(av) - float(bv)) < 1e-9:
                    continue
            except (TypeError, ValueError):
                pass
            if str(av).strip() != str(bv).strip():
                return False
        return True

    for k in removed_keys:
        where = " AND ".join(f"{bk} = ?" for bk in spec.business_keys)
        conn.execute(
            f"UPDATE {spec.table} SET valid_to_period = ? WHERE valid_to_period IS NULL AND {where}",
            [prev_period, *k],
        )
        stats.closed_missing += 1

    rows_to_insert: list[dict] = []
    for k in common_keys:
        existing = open_by_key[k]
        new_vals = src_by_key[k]
        if _vals_equal(existing, new_vals):
            stats.noop += 1
            continue
        existing_valid_from = existing.get("valid_from_period")
        if str(existing_valid_from) == period:
            sets = ", ".join(f"{c} = ?" for c in spec.attr_cols) if spec.attr_cols else ""
            set_clause = ", ".join(filter(None, [sets, "source_sha256 = ?"]))
            params: list[Any] = []
            for c in spec.attr_cols:
                params.append(_py_value(new_vals.get(c)))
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
            new_row = {bk: kv for bk, kv in zip(spec.business_keys, k)}
            for c in spec.attr_cols:
                new_row[c] = _py_value(new_vals.get(c))
            new_row["valid_from_period"] = period
            new_row["valid_to_period"] = None
            new_row["source_sha256"] = sha
            rows_to_insert.append(new_row)
            stats.updated_attrs += 1

    for k in new_keys:
        new_vals = src_by_key[k]
        new_row = {bk: kv for bk, kv in zip(spec.business_keys, k)}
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

    # Repack into the LoadResult shape callers expect.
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
