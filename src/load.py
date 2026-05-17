"""
Warehouse load pipeline — replaces the foldered snapshot/promote/curated/finalized
lifecycle with a single `load <period>` verb against data/warehouse.duckdb.

Lifecycle (Phase 2)
-------------------
1. Open the warehouse with a write lock; assert period is writable.
2. Call prepare_data.prepare(period, config) → dict of in-memory DataFrames.
3. (optional) Run SCD diff for each mapping file in mappings/current/ against
   the corresponding dim_*_mapping table — see _apply_scd_diff().
4. Register the prepared DataFrames + non-SCD reference lookups as DuckDB
   temp views, then execute the fact_revenue / fact_backlog / fact_gl /
   fact_misship_ledger transforms inside a single transaction.
5. Compute affected_periods from the misship ledger rows being inserted.
6. UPSERT control_period (status=DRAFT) and INSERT audit_run (run_type='load').
7. After the load transaction commits, call rebuild_adjusted() for every
   affected period — fact_revenue_adjusted is rebuilt with its own per-period
   transactions and its own audit_run rows (run_type='adjusted_rebuild',
   triggered_by_run_id=<load run_id>).

CLI
---
    python -m src.load <YYYY-MM> [--config PATH] [--no-update-mappings] [--dry-run]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from src import warehouse
from src.adjusted import rebuild_adjusted
from src.config import PipelineConfig, load_config
from src.prepare_data import prepare as prepare_data

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Mapping registry — driven by the spec's Phase 2 mapping handling rules.
#
# Each entry describes:
#   table          – dim_*_mapping table in the warehouse
#   filename       – source xlsx under mappings/current/
#   business_keys  – columns that identify a row (composite supported)
#   attr_cols      – attribute columns (used for SCD change-detection)
#   col_renames    – Excel header → dim column rename map (applied after
#                    snake_case normalisation).  Use this when source headers
#                    don't already match dim column names.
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
    # dim_site_mapping — no current xlsx; skipped at runtime.
)


# Non-SCD reference lookups used only by the fact_revenue transform.
# These are not historically tracked; they're read directly from
# mappings/current/ each load.  Mirrors the legacy customer_oem_lookup /
# billto_customer_lookup / country_lookup / wh_cost_multiplier /
# wh_reporting_lookup behaviour.
_REFERENCE_LOOKUPS: tuple[tuple[str, str], ...] = (
    ("ref_customer_oem",     "customer_oem_lookup.xlsx"),
    ("ref_billto_customer",  "billto_customer_lookup.xlsx"),
    ("ref_country",          "country_lookup.xlsx"),
    ("ref_wh_cost_mult",     "wh_cost_multiplier.xlsx"),
    ("ref_wh_reporting",     "wh_reporting_lookup.xlsx"),
)


# Item-cost FX defaults (used when map_item_cost_fx_rates.csv is absent).
_ITEM_COST_FX_DEFAULTS: list[tuple[str, float, str]] = [
    ("HSIOVTNM", 1.0,   "Item-cost currency is already USD"),
    ("HSIOCHN",  0.15,  "China/CFC item-cost conversion to USD"),
    ("HSIOCFC",  0.15,  "China/CFC item-cost conversion to USD"),
    ("HSIOIN",   0.010, "India item-cost conversion to USD"),
    ("DEFAULT",  1.0,   "Default fallback rate"),
]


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
    """Return the previous calendar month as YYYY-MM ('2026-04' → '2026-03')."""
    year, month = period.split("-")
    y, m = int(year), int(month)
    m -= 1
    if m == 0:
        m, y = 12, y - 1
    return f"{y:04d}-{m:02d}"


def _normalise_cols_pandas(df: pd.DataFrame) -> pd.DataFrame:
    """Snake-case columns (same convention as prepare_data._sanitize_col)."""
    import re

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
    # Strip strings
    for col in df.columns:
        if df[col].dtype == object:
            df[col] = df[col].map(lambda v: v.strip() if isinstance(v, str) else v)
    return df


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
    """
    Apply SCD-2 diff rules to a dim_*_mapping table.

    Rules (from the database-transformation spec, Phase 2):
      - New key in Excel → INSERT (valid_from=period, valid_to=NULL, source_sha256)
      - Same key, identical attrs → no-op
      - Same key, different attrs → UPDATE old.valid_to=<period-1>, INSERT new
      - Key in dim, missing from Excel → UPDATE old.valid_to=<period-1>
      - Same-period idempotency: if existing open row has valid_from == period,
        UPDATE in place rather than chain a new SCD record.
    """
    stats = ScdDiffStats(table=spec.table)
    src_path = mappings_dir / spec.filename
    if not src_path.exists():
        logger.info("SCD: %s — source file not present, skipping (%s)", spec.table, src_path)
        return stats

    sha = _sha256_file(src_path)
    src = _read_mapping_xlsx(src_path, col_renames=spec.col_renames)

    # Keep only the columns the dim table expects
    expected_cols = list(spec.business_keys) + list(spec.attr_cols)
    missing = [c for c in expected_cols if c not in src.columns]
    if missing:
        logger.warning(
            "SCD: %s — source file missing columns %s; filling NULL", spec.table, missing
        )
        for c in missing:
            src[c] = None
    src = src[expected_cols].copy()

    # Drop rows where any business key is null/blank
    for bk in spec.business_keys:
        src = src[src[bk].notna() & (src[bk].astype(str).str.strip() != "")]

    # Dedupe in source on business keys (keep first)
    src = src.drop_duplicates(subset=list(spec.business_keys), keep="first")

    prev_period = _period_minus_one_month(period)

    # Read currently-open rows
    bk_cols_csv = ", ".join(spec.business_keys)
    attr_cols_csv = ", ".join(spec.attr_cols) if spec.attr_cols else ""
    select_cols = bk_cols_csv + (", " + attr_cols_csv if attr_cols_csv else "") + ", valid_from_period"
    open_rows = conn.execute(
        f"SELECT {select_cols} FROM {spec.table} WHERE valid_to_period IS NULL"
    ).fetchdf()

    # Build comparison sets keyed by business key tuple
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

    # ---- detect actions ----
    new_keys = set(src_by_key.keys()) - set(open_by_key.keys())
    removed_keys = set(open_by_key.keys()) - set(src_by_key.keys())
    common_keys = set(src_by_key.keys()) & set(open_by_key.keys())

    def _vals_equal(a: dict, b: dict) -> bool:
        for c in spec.attr_cols:
            av = a.get(c)
            bv = b.get(c)
            if pd.isna(av) and pd.isna(bv):
                continue
            if pd.isna(av) or pd.isna(bv):
                return False
            # numeric tolerance for floats
            try:
                if abs(float(av) - float(bv)) < 1e-9:
                    continue
            except (TypeError, ValueError):
                pass
            if str(av).strip() != str(bv).strip():
                return False
        return True

    # ---- apply ----

    # 4a. Keys missing from Excel → close them
    for k in removed_keys:
        where = " AND ".join(f"{bk} = ?" for bk in spec.business_keys)
        conn.execute(
            f"UPDATE {spec.table} SET valid_to_period = ? "
            f"WHERE valid_to_period IS NULL AND {where}",
            [prev_period, *k],
        )
        stats.closed_missing += 1

    # 4b. Common keys → no-op / in-place / chain
    rows_to_insert: list[dict] = []
    for k in common_keys:
        existing = open_by_key[k]
        new_vals = src_by_key[k]
        if _vals_equal(existing, new_vals):
            stats.noop += 1
            continue

        existing_valid_from = existing.get("valid_from_period")
        if str(existing_valid_from) == period:
            # Same-period idempotency — UPDATE in place
            sets = ", ".join(f"{c} = ?" for c in spec.attr_cols) if spec.attr_cols else ""
            extra = ("source_sha256 = ?")
            set_clause = ", ".join(filter(None, [sets, extra]))
            params: list[Any] = []
            for c in spec.attr_cols:
                params.append(_py_value(new_vals.get(c)))
            params.append(sha)
            where = " AND ".join(f"{bk} = ?" for bk in spec.business_keys)
            params.extend(k)
            conn.execute(
                f"UPDATE {spec.table} SET {set_clause} "
                f"WHERE valid_to_period IS NULL AND {where}",
                params,
            )
            stats.in_place_updated += 1
        else:
            # Close old row, insert new
            where = " AND ".join(f"{bk} = ?" for bk in spec.business_keys)
            conn.execute(
                f"UPDATE {spec.table} SET valid_to_period = ? "
                f"WHERE valid_to_period IS NULL AND {where}",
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

    # 4c. New keys → insert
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


def _py_value(v: Any) -> Any:
    """Coerce pandas/numpy NaN to None for DuckDB bind."""
    try:
        if v is None or pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


# ---------------------------------------------------------------------------
# Fact builders
# ---------------------------------------------------------------------------

def _register_reference_lookups(conn, mappings_dir: Path) -> dict[str, str]:
    """Register the small non-SCD reference lookups as temp views.

    Returns a dict of {view_name: source_path or "(empty)"} for logging.
    """
    info: dict[str, str] = {}
    for view_name, filename in _REFERENCE_LOOKUPS:
        path = mappings_dir / filename
        if path.exists():
            df = _read_mapping_xlsx(path)
            conn.register(view_name, df)
            info[view_name] = str(path)
        else:
            # Register an empty placeholder so SQL still binds
            cols_per_lookup = {
                "ref_customer_oem":     ["end_cust_key", "oem_re"],
                "ref_billto_customer":  ["bill_to_key", "billto_cust_name_re"],
                "ref_country":          ["ship_to_country_key", "country_re"],
                "ref_wh_cost_mult":     ["emt_supplier2", "multiplier"],
                "ref_wh_reporting":     ["emt_supplier2", "wh_re"],
            }
            empty = pd.DataFrame({c: pd.Series(dtype="object") for c in cols_per_lookup[view_name]})
            conn.register(view_name, empty)
            info[view_name] = "(empty)"
    return info


def _register_fx_rates(conn, mappings_dir: Path) -> None:
    """Register map_item_cost_fx_rates view from CSV or built-in defaults."""
    csv_path = mappings_dir / "map_item_cost_fx_rates.csv"
    if csv_path.exists():
        df = pd.read_csv(csv_path)
        df.columns = [c.strip().lower() for c in df.columns]
        df["domain"] = df["domain"].astype(str).str.strip().str.upper()
        df["item_cost_fx_rate"] = pd.to_numeric(df["item_cost_fx_rate"], errors="coerce")
        if "currency_note" in df.columns:
            df["currency_note"] = df["currency_note"].astype(str).str.strip()
    else:
        df = pd.DataFrame({
            "domain":             [r[0] for r in _ITEM_COST_FX_DEFAULTS],
            "item_cost_fx_rate":  [r[1] for r in _ITEM_COST_FX_DEFAULTS],
            "currency_note":      [r[2] for r in _ITEM_COST_FX_DEFAULTS],
        })
    conn.register("ref_item_cost_fx_rates", df)


_FACT_REVENUE_SQL = r"""
WITH stg_revenue AS (
    SELECT
      TRY_CAST(inv_yyyymm AS INTEGER)                                       AS inv_yyyymm,
      NULLIF(TRIM(CAST(inv_date AS VARCHAR)),                       '')      AS inv_date,
      NULLIF(TRIM(CAST(ord_yyyymm AS VARCHAR)),                     '')      AS ord_yyyymm,
      NULLIF(TRIM(CAST(ord_date AS VARCHAR)),                       '')      AS ord_date,
      NULLIF(TRIM(CAST(endcust AS VARCHAR)),                        '')      AS end_cust,
      NULLIF(TRIM(CAST(bill_to AS VARCHAR)),                        '')      AS bill_to,
      NULLIF(TRIM(CAST(customer_name AS VARCHAR)),                  '')      AS customer_name,
      NULLIF(TRIM(CAST(cust_type AS VARCHAR)),                      '')      AS cust_type,
      NULLIF(TRIM(CAST(order_line AS VARCHAR)),                     '')      AS order_line,
      NULLIF(TRIM(CAST(sales_order AS VARCHAR)),                    '')      AS sales_order,
      NULLIF(TRIM(CAST(line AS VARCHAR)),                           '')      AS line,
      NULLIF(TRIM(CAST(customer_po AS VARCHAR)),                    '')      AS customer_po,
      NULLIF(TRIM(CAST(ord_type AS VARCHAR)),                       '')      AS ord_type,
      NULLIF(TRIM(CAST(invoice_number AS VARCHAR)),                 '')      AS invoice_number,
      NULLIF(TRIM(CAST(pc AS VARCHAR)),                             '')      AS pc,
      NULLIF(TRIM(CAST(pg AS VARCHAR)),                             '')      AS pg,
      NULLIF(TRIM(CAST(item_group AS VARCHAR)),                     '')      AS item_group,
      NULLIF(TRIM(CAST(item_number AS VARCHAR)),                    '')      AS item_number,
      NULLIF(TRIM(CAST(pn_nohyphen AS VARCHAR)),                    '')      AS pn_no_hyphen,
      NULLIF(TRIM(CAST(customer_item AS VARCHAR)),                  '')      AS customer_item,
      TRY_CAST(qty_invoiced AS DOUBLE)                                       AS qty_invoiced,
      TRY_CAST(ext_inv_val_usd AS DOUBLE)                                    AS ext_inv_val,
      NULLIF(TRIM(CAST(shipto AS VARCHAR)),                         '')      AS ship_to,
      NULLIF(TRIM(CAST(shiptocust AS VARCHAR)),                     '')      AS ship_to_cust,
      NULLIF(TRIM(CAST(shipto_country AS VARCHAR)),                 '')      AS ship_to_country,
      NULLIF(TRIM(CAST(shipto_city AS VARCHAR)),                    '')      AS ship_to_city,
      TRY_CAST(price_usd AS DOUBLE)                                          AS so_price,
      TRY_CAST(std_cost_usd AS DOUBLE)                                       AS cost,
      TRY_CAST(ext_gm_usd AS DOUBLE)                                         AS ext_gm,
      TRY_CAST(ext_inv_val_originalcurrency AS DOUBLE)                       AS ext_inv_val_original_currency,
      TRY_CAST(price_originalcurrency AS DOUBLE)                             AS price_original_currency,
      TRY_CAST(std_cost_originalcurrency AS DOUBLE)                          AS std_cost_original_currency,
      TRY_CAST(ext_gm_originalcurrency AS DOUBLE)                            AS ext_gm_original_currency,
      NULLIF(TRIM(CAST(description AS VARCHAR)),                    '')      AS description,
      NULLIF(TRIM(CAST(site AS VARCHAR)),                           '')      AS site,
      NULLIF(TRIM(CAST(emt_supplier AS VARCHAR)),                   '')      AS emt_supplier,
      NULLIF(TRIM(CAST(emt_supplier2 AS VARCHAR)),                  '')      AS emt_supplier2,
      NULLIF(TRIM(CAST(emt_type AS VARCHAR)),                       '')      AS emt_type,
      NULLIF(TRIM(CAST(user_id AS VARCHAR)),                        '')      AS user_id,
      NULLIF(TRIM(CAST(item_added AS VARCHAR)),                     '')      AS item_added,
      NULLIF(TRIM(CAST(design_group AS VARCHAR)),                   '')      AS design_group,
      NULLIF(TRIM(CAST(remarks AS VARCHAR)),                        '')      AS remarks,
      TRY_CAST(exch_rates AS DOUBLE)                                         AS exch_rates,
      NULLIF(TRIM(CAST(domain AS VARCHAR)),                         '')      AS domain,
      NULLIF(TRIM(CAST(currency_original AS VARCHAR)),              '')      AS currency_original
    FROM v_raw_revenue
    WHERE TRY_CAST(inv_yyyymm AS INTEGER) IS NOT NULL
),

excluded AS (
  SELECT
    UPPER(TRIM(CAST(bill_to_exclude AS VARCHAR))) AS bill_to_exclude,
    COALESCE(UPPER(TRIM(CAST(domain AS VARCHAR))), '') AS domain
  FROM dim_billto_exclude
  WHERE valid_to_period IS NULL OR @period <= valid_to_period
),

revenue AS (
  SELECT r.*
  FROM stg_revenue r
  WHERE NOT EXISTS (
    SELECT 1 FROM excluded e
    WHERE e.bill_to_exclude = UPPER(TRIM(COALESCE(r.bill_to, '')))
      AND (e.domain = '' OR e.domain = UPPER(TRIM(COALESCE(r.domain, ''))))
  )
),

ic_raw AS (
  SELECT
    UPPER(TRIM(COALESCE(
      NULLIF(TRIM(CAST(source_domain AS VARCHAR)), ''),
      CASE
        WHEN UPPER(CAST(source_file AS VARCHAR)) LIKE '%HSIOCHN%'  THEN 'HSIOCHN'
        WHEN UPPER(CAST(source_file AS VARCHAR)) LIKE '%HSIOCFC%'  THEN 'HSIOCFC'
        WHEN UPPER(CAST(source_file AS VARCHAR)) LIKE '%HSIOIN%'   THEN 'HSIOIN'
        WHEN UPPER(CAST(source_file AS VARCHAR)) LIKE '%HSIOVTNM%' THEN 'HSIOVTNM'
        ELSE ''
      END
    ))) AS domain,
    UPPER(TRIM(CAST(site AS VARCHAR)))         AS site,
    UPPER(TRIM(CAST(item AS VARCHAR)))         AS item_number,
    TRIM(CAST(COALESCE(cost_set, '') AS VARCHAR))      AS cost_set,
    TRIM(CAST(COALESCE(cost_set_type, '') AS VARCHAR)) AS cost_set_type,
    TRY_CAST(cost_total AS DOUBLE)                     AS cost_total_local,
    CAST(cost_update AS VARCHAR)                       AS cost_update,
    COALESCE(TRY_CAST(material_tl AS DOUBLE), 0.0)     AS material_tl_local,
    COALESCE(TRY_CAST(labor_tl AS DOUBLE), 0.0)        AS labor_tl_local,
    COALESCE(TRY_CAST(burden_tl AS DOUBLE), 0.0)       AS burden_tl_local,
    COALESCE(TRY_CAST(overhead_tl AS DOUBLE), 0.0)     AS overhead_tl_local,
    COALESCE(TRY_CAST(subcontract_tl AS DOUBLE), 0.0)  AS subcontract_tl_local,
    COALESCE(TRY_CAST(material_ll AS DOUBLE), 0.0)     AS material_ll_local,
    COALESCE(TRY_CAST(labor_ll AS DOUBLE), 0.0)        AS labor_ll_local,
    COALESCE(TRY_CAST(burden_ll AS DOUBLE), 0.0)       AS burden_ll_local,
    COALESCE(TRY_CAST(overhead_ll AS DOUBLE), 0.0)     AS overhead_ll_local,
    COALESCE(TRY_CAST(subcontract_ll AS DOUBLE), 0.0)  AS subcontract_ll_local,
    CAST(source_key AS VARCHAR)                        AS source_key
  FROM v_raw_item_cost
  WHERE NULLIF(TRIM(CAST(item AS VARCHAR)), '') IS NOT NULL
),

fx AS (
  SELECT UPPER(TRIM(CAST(domain AS VARCHAR))) AS domain,
         TRY_CAST(item_cost_fx_rate AS DOUBLE) AS item_cost_fx_rate
  FROM ref_item_cost_fx_rates
  WHERE UPPER(TRIM(CAST(domain AS VARCHAR))) <> 'DEFAULT'
),

default_fx AS (
  SELECT TRY_CAST(item_cost_fx_rate AS DOUBLE) AS item_cost_fx_rate
  FROM ref_item_cost_fx_rates
  WHERE UPPER(TRIM(CAST(domain AS VARCHAR))) = 'DEFAULT'
  LIMIT 1
),

ic_joined AS (
  SELECT
    r.*,
    COALESCE(fx.item_cost_fx_rate, (SELECT item_cost_fx_rate FROM default_fx), 1.0) AS item_cost_fx_rate,
    CASE WHEN fx.item_cost_fx_rate IS NOT NULL THEN 'KNOWN_DOMAIN_FX' ELSE 'DEFAULT_FX_RATE' END
      AS item_cost_fx_rate_status
  FROM ic_raw r
  LEFT JOIN fx ON r.domain = fx.domain
),

ic_ranked AS (
  SELECT
    j.*,
    COALESCE(j.cost_total_local, 0.0) * j.item_cost_fx_rate                              AS cost_total_usd_unit,
    (j.material_tl_local + j.material_ll_local) * j.item_cost_fx_rate                    AS dm_usd_unit,
    (j.labor_tl_local + j.labor_ll_local) * j.item_cost_fx_rate                          AS dl_usd_unit,
    (j.burden_tl_local + j.burden_ll_local + j.overhead_tl_local + j.overhead_ll_local)
        * j.item_cost_fx_rate                                                            AS burden_usd_unit,
    (j.subcontract_tl_local + j.subcontract_ll_local) * j.item_cost_fx_rate              AS landing_usd_unit,
    ROW_NUMBER() OVER (PARTITION BY j.domain, j.site, j.item_number
      ORDER BY
        CASE WHEN LOWER(j.cost_set) = 'standard' THEN 0 ELSE 1 END,
        CASE WHEN LOWER(j.cost_set_type) = 'gl' THEN 0 ELSE 1 END,
        TRY_CAST(j.cost_update AS DATE) DESC NULLS LAST,
        j.source_key) AS item_cost_rank,
    ROW_NUMBER() OVER (PARTITION BY j.domain, j.item_number
      ORDER BY
        CASE WHEN LOWER(j.cost_set) = 'standard' THEN 0 ELSE 1 END,
        CASE WHEN LOWER(j.cost_set_type) = 'gl' THEN 0 ELSE 1 END,
        TRY_CAST(j.cost_update AS DATE) DESC NULLS LAST,
        j.source_key) AS item_cost_domain_rank
  FROM ic_joined j
),

ic_exact AS (
  SELECT domain, site, item_number, dm_usd_unit, dl_usd_unit, burden_usd_unit,
         landing_usd_unit, cost_total_usd_unit, item_cost_fx_rate, item_cost_fx_rate_status
  FROM ic_ranked WHERE item_cost_rank = 1
),

ic_fallback AS (
  SELECT domain, item_number, dm_usd_unit, dl_usd_unit, burden_usd_unit,
         landing_usd_unit, cost_total_usd_unit, item_cost_fx_rate, item_cost_fx_rate_status
  FROM ic_ranked WHERE item_cost_domain_rank = 1
),

map_item_cost AS (
  SELECT
    UPPER(TRIM(CAST(warehouse_code AS VARCHAR))) AS warehouse_code,
    UPPER(TRIM(CAST(item_number AS VARCHAR)))    AS item_number,
    consol_usd_dm_unit, consol_usd_dl_unit, consol_usd_burden_unit,
    tor_landing_unit, tor_total_unit,
    ROW_NUMBER() OVER (
      PARTITION BY UPPER(TRIM(CAST(warehouse_code AS VARCHAR))),
                   UPPER(TRIM(CAST(item_number    AS VARCHAR)))
      ORDER BY (SELECT NULL)) AS rn
  FROM dim_item_cost
  WHERE (valid_to_period IS NULL OR @period <= valid_to_period)
    AND @period >= valid_from_period
),

map_item_cost_d AS (
  SELECT * FROM map_item_cost WHERE rn = 1
),

ref_customer_oem_d AS (
  SELECT
    UPPER(TRIM(CAST(end_cust_key AS VARCHAR))) AS end_cust_key,
    TRIM(CAST(oem_re AS VARCHAR))              AS oem_re,
    ROW_NUMBER() OVER (PARTITION BY UPPER(TRIM(CAST(end_cust_key AS VARCHAR)))
                       ORDER BY (SELECT NULL)) AS rn
  FROM ref_customer_oem
  WHERE NULLIF(TRIM(CAST(end_cust_key AS VARCHAR)), '') IS NOT NULL
),

ref_billto_customer_d AS (
  SELECT
    UPPER(TRIM(CAST(bill_to_key AS VARCHAR))) AS bill_to_key,
    TRIM(CAST(billto_cust_name_re AS VARCHAR)) AS billto_cust_name_re,
    ROW_NUMBER() OVER (PARTITION BY UPPER(TRIM(CAST(bill_to_key AS VARCHAR)))
                       ORDER BY (SELECT NULL)) AS rn
  FROM ref_billto_customer
  WHERE NULLIF(TRIM(CAST(bill_to_key AS VARCHAR)), '') IS NOT NULL
),

ref_country_d AS (
  SELECT
    UPPER(TRIM(CAST(ship_to_country_key AS VARCHAR))) AS ship_to_country_key,
    TRIM(CAST(country_re AS VARCHAR))                 AS country_re,
    ROW_NUMBER() OVER (PARTITION BY UPPER(TRIM(CAST(ship_to_country_key AS VARCHAR)))
                       ORDER BY (SELECT NULL)) AS rn
  FROM ref_country
  WHERE NULLIF(TRIM(CAST(ship_to_country_key AS VARCHAR)), '') IS NOT NULL
),

ref_wh_reporting_d AS (
  SELECT
    UPPER(TRIM(CAST(emt_supplier2 AS VARCHAR))) AS emt_supplier2,
    TRIM(CAST(wh_re AS VARCHAR))                AS wh_re,
    ROW_NUMBER() OVER (PARTITION BY UPPER(TRIM(CAST(emt_supplier2 AS VARCHAR)))
                       ORDER BY (SELECT NULL)) AS rn
  FROM ref_wh_reporting
  WHERE NULLIF(TRIM(CAST(emt_supplier2 AS VARCHAR)), '') IS NOT NULL
),

ref_wh_cost_mult_d AS (
  SELECT
    UPPER(TRIM(CAST(emt_supplier2 AS VARCHAR))) AS emt_supplier2,
    TRY_CAST(multiplier AS DOUBLE)              AS multiplier,
    ROW_NUMBER() OVER (PARTITION BY UPPER(TRIM(CAST(emt_supplier2 AS VARCHAR)))
                       ORDER BY (SELECT NULL)) AS rn
  FROM ref_wh_cost_mult
  WHERE NULLIF(TRIM(CAST(emt_supplier2 AS VARCHAR)), '') IS NOT NULL
),

base AS (
  SELECT
    r.*,
    UPPER(TRIM(r.emt_supplier2))    AS emt_supplier2_key,
    UPPER(TRIM(r.item_number))      AS item_number_key,
    UPPER(TRIM(r.end_cust))         AS end_cust_key,
    UPPER(TRIM(r.bill_to))          AS bill_to_key,
    UPPER(TRIM(r.ship_to_country))  AS ship_to_country_key,
    UPPER(TRIM(r.domain))           AS domain_key,
    UPPER(TRIM(r.site))             AS site_key
  FROM revenue r
),

joined AS (
  SELECT
    b.*,
    COALESCE(ie.dm_usd_unit,          iff.dm_usd_unit)          AS ic_dm_usd_unit,
    COALESCE(ie.dl_usd_unit,          iff.dl_usd_unit)          AS ic_dl_usd_unit,
    COALESCE(ie.burden_usd_unit,      iff.burden_usd_unit)      AS ic_burden_usd_unit,
    COALESCE(ie.landing_usd_unit,     iff.landing_usd_unit)     AS ic_landing_usd_unit,
    COALESCE(ie.cost_total_usd_unit,  iff.cost_total_usd_unit)  AS ic_cost_total_usd_unit,
    COALESCE(ie.item_cost_fx_rate,    iff.item_cost_fx_rate)    AS ic_fx_rate,
    COALESCE(ie.item_cost_fx_rate_status, iff.item_cost_fx_rate_status) AS ic_fx_rate_status,
    CASE
      WHEN ie.item_number IS NOT NULL  THEN 'MATCHED_DOMAIN_SITE_ITEM'
      WHEN iff.item_number IS NOT NULL THEN 'MATCHED_DOMAIN_ITEM_FALLBACK'
      ELSE 'UNMAPPED_ITEM_COST'
    END AS item_cost_match_status,
    ic_old.consol_usd_dm_unit, ic_old.consol_usd_dl_unit,
    ic_old.consol_usd_burden_unit, ic_old.tor_landing_unit, ic_old.tor_total_unit,
    co.oem_re                AS oem_re_lookup,
    bc.billto_cust_name_re   AS billto_lookup,
    cr.country_re            AS country_re_lookup,
    wh.wh_re                 AS wh_re_lookup,
    cm.multiplier            AS cost_multiplier,
    cmd.multiplier           AS default_cost_multiplier
  FROM base b
  LEFT JOIN ic_exact ie
    ON b.domain_key = ie.domain AND b.site_key = ie.site AND b.item_number_key = ie.item_number
  LEFT JOIN ic_fallback iff
    ON b.domain_key = iff.domain AND b.item_number_key = iff.item_number
  LEFT JOIN map_item_cost_d ic_old
    ON b.emt_supplier2_key = ic_old.warehouse_code AND b.item_number_key = ic_old.item_number
  LEFT JOIN ref_customer_oem_d co     ON b.end_cust_key = co.end_cust_key
  LEFT JOIN ref_billto_customer_d bc  ON b.bill_to_key = bc.bill_to_key
  LEFT JOIN ref_country_d cr          ON b.ship_to_country_key = cr.ship_to_country_key
  LEFT JOIN ref_wh_reporting_d wh     ON b.emt_supplier2_key = wh.emt_supplier2
  LEFT JOIN ref_wh_cost_mult_d cm     ON b.emt_supplier2_key = cm.emt_supplier2
  LEFT JOIN ref_wh_cost_mult_d cmd    ON cmd.emt_supplier2 = 'DEFAULT'
),

calc AS (
  SELECT j.*,
    COALESCE(j.consol_usd_dm_unit,      0.0) * COALESCE(j.qty_invoiced, 0.0) AS dm_usd,
    COALESCE(j.consol_usd_dl_unit,      0.0) * COALESCE(j.qty_invoiced, 0.0) AS dl,
    COALESCE(j.consol_usd_burden_unit,  0.0) * COALESCE(j.qty_invoiced, 0.0) AS burden,
    COALESCE(j.tor_landing_unit,        0.0) * COALESCE(j.qty_invoiced, 0.0) AS landing,
    COALESCE(j.tor_total_unit,          0.0) * COALESCE(j.qty_invoiced, 0.0) AS tor_total
  FROM joined j
),

final AS (
  SELECT c.*,
    CASE
      WHEN c.domain IN ('HSIOCHN', 'HSIOCFC') THEN c.ext_gm
      ELSE c.ext_inv_val - (
        (c.ext_inv_val - c.ext_gm)
        * COALESCE(c.cost_multiplier, c.default_cost_multiplier, 0.900408)
      )
    END                                       AS consol_sm_usd,
    c.dm_usd + c.dl + c.burden + c.landing    AS calc_consol_cost
  FROM calc c
)

SELECT
  ? AS report_period,
  CAST(inv_yyyymm AS VARCHAR)                        AS inv_yyyymm,
  TRY_CAST(inv_date AS DATE)                         AS inv_date,
  ord_yyyymm,
  TRY_CAST(ord_date AS DATE)                         AS ord_date,
  end_cust,
  bill_to,
  customer_name                                      AS name,
  cust_type,
  order_line                                         AS order_icoe,
  sales_order,
  line                                               AS icoe,
  customer_po,
  ord_type,
  invoice_number,
  pc,
  pg,
  item_group,
  item_number,
  pn_no_hyphen                                       AS pn_nohyphen,
  customer_item,
  qty_invoiced,
  ext_inv_val                                        AS ext_inv_val,
  ship_to,
  ship_to_cust,
  ship_to_country,
  ship_to_city,
  so_price,
  cost,
  ext_gm,
  ext_inv_val_original_currency,
  price_original_currency,
  std_cost_original_currency,
  ext_gm_original_currency,
  description,
  site,
  emt_supplier,
  emt_supplier2,
  emt_type,
  user_id,
  item_added,
  design_group,
  remarks,
  exch_rates,
  domain,
  currency_original,
  consol_sm_usd,
  dm_usd,
  dl,
  burden,
  landing,
  ext_inv_val - consol_sm_usd                        AS consol_cost,
  calc_consol_cost,
  CASE WHEN tor_total = 0 AND dm_usd = 0 THEN 0.0
       ELSE ext_inv_val - calc_consol_cost
  END                                                AS calc_sm,
  calc_consol_cost - (ext_inv_val - consol_sm_usd)   AS diff_cost,
  tor_total,
  ord_yyyymm                                         AS date_booked,
  CASE
    WHEN ord_type = 'V' THEN 'VMI'
    WHEN inv_yyyymm = TRY_CAST(ord_yyyymm AS INTEGER) THEN 'B&B'
    ELSE 'Backlog'
  END                                                AS source,
  CASE
    WHEN TRIM(end_cust) = 'Disti' AND cust_type = 'DIS'  THEN 'Distribution'
    WHEN TRIM(end_cust) = 'Disti' AND cust_type <> 'DIS' THEN 'OTHER OEM'
    ELSE COALESCE(oem_re_lookup, 'OTHER OEM')
  END                                                AS oem_re,
  COALESCE(billto_lookup,
    CASE
      WHEN cust_type = 'OEM' THEN 'OTHER OEM'
      WHEN cust_type = 'DIS' THEN 'OTHER DISTI'
      WHEN cust_type = 'ICO' THEN 'OTHER INTRA'
      ELSE 'OTHER OEM'
    END)                                             AS billto_cust_name_re,
  CASE
    WHEN cust_type = 'DIS' THEN 'DIS'
    WHEN cust_type = 'ICO' THEN 'ICO'
    ELSE 'OEM'
  END                                                AS channel,
  country_re_lookup                                  AS country_re,
  wh_re_lookup                                       AS wh_re,
  CASE WHEN TRIM(pg) = 'XFP,XFP+' THEN 'XFP' ELSE TRIM(pg) END AS prod_series_re,
  CASE WHEN tor_total_unit IS NOT NULL THEN 'MATCHED_WAREHOUSE_ITEM'
       ELSE 'UNMAPPED_ITEM_COST' END                 AS item_cost_match_status,
  CASE WHEN country_re_lookup IS NULL THEN 'UNMAPPED' ELSE 'MAPPED' END AS country_mapping_status,
  CASE WHEN oem_re_lookup IS NULL AND TRIM(end_cust) NOT IN ('Disti', '') THEN 'FALLBACK'
       ELSE 'MAPPED' END                             AS oem_mapping_status,
  ic_fx_rate                                         AS item_cost_fx_rate,
  ic_fx_rate_status                                  AS item_cost_fx_rate_status,
  ic_cost_total_usd_unit                             AS item_cost_total_usd_unit,
  ? AS load_run_id,
  CURRENT_TIMESTAMP AS loaded_at
FROM final
"""


_FACT_BACKLOG_SQL = r"""
SELECT
  ? AS report_period,
  NULLIF(TRIM(CAST(order_line AS VARCHAR)), '')      AS order_line,
  NULLIF(TRIM(CAST(sales_order AS VARCHAR)), '')     AS sales_order,
  NULLIF(TRIM(CAST(line AS VARCHAR)), '')            AS line,
  NULLIF(TRIM(CAST(ord_type AS VARCHAR)), '')        AS ord_type,
  NULLIF(TRIM(CAST(due_yyyymm AS VARCHAR)), '')      AS due_yyyymm,
  NULLIF(TRIM(CAST(req_yyyymm AS VARCHAR)), '')      AS req_yyyymm,
  NULLIF(TRIM(CAST(ord_yyyymm AS VARCHAR)), '')      AS ord_yyyymm,
  NULLIF(TRIM(CAST(prom_yyyymm AS VARCHAR)), '')     AS prom_yyyymm,
  TRY_CAST(due_date AS DATE)                         AS due_date,
  TRY_CAST(reqd_date AS DATE)                        AS reqd_date,
  TRY_CAST(ord_date AS DATE)                         AS ord_date,
  TRY_CAST(promdate AS DATE)                         AS prom_date,
  NULLIF(TRIM(CAST(endcust AS VARCHAR)), '')         AS end_cust,
  NULLIF(TRIM(CAST(pc AS VARCHAR)), '')              AS pc,
  NULLIF(TRIM(CAST(pg AS VARCHAR)), '')              AS pg,
  NULLIF(TRIM(CAST(item_group AS VARCHAR)), '')      AS item_group,
  NULLIF(TRIM(CAST(item_number AS VARCHAR)), '')     AS item_number,
  NULLIF(TRIM(CAST(pn_nohyphen AS VARCHAR)), '')     AS pn_no_hyphen,
  NULLIF(TRIM(CAST(customer_item AS VARCHAR)), '')   AS customer_item,
  NULLIF(TRIM(CAST(bill_to AS VARCHAR)), '')         AS bill_to,
  NULLIF(TRIM(CAST(customer_name AS VARCHAR)), '')   AS customer_name,
  NULLIF(TRIM(CAST(cust_type AS VARCHAR)), '')       AS cust_type,
  TRY_CAST(backlog_qty AS BIGINT)                    AS backlog_qty,
  TRY_CAST(ext_backlog_val_usd AS DOUBLE)            AS ext_backlog_val_usd,
  NULLIF(TRIM(CAST(buyer_planner AS VARCHAR)), '')   AS buyer_planner,
  NULLIF(TRIM(CAST(purchase_order AS VARCHAR)), '')  AS purchase_order,
  NULLIF(TRIM(CAST(shipto AS VARCHAR)), '')          AS ship_to,
  NULLIF(TRIM(CAST(shiptocust AS VARCHAR)), '')      AS ship_to_cust,
  NULLIF(TRIM(CAST(shipto_cntry AS VARCHAR)), '')    AS ship_to_cntry,
  NULLIF(TRIM(CAST(city AS VARCHAR)), '')            AS city,
  TRY_CAST(price_usd AS DOUBLE)                      AS price_usd,
  TRY_CAST(std_cost_usd AS DOUBLE)                   AS std_cost_usd,
  TRY_CAST(ext_margin_usd AS DOUBLE)                 AS ext_margin_usd,
  TRY_CAST(ext_backlog_val_originalcurrency AS DOUBLE) AS ext_backlog_val_original,
  TRY_CAST(price_originalcurrency AS DOUBLE)         AS price_original,
  TRY_CAST(std_cost_originalcurrency AS DOUBLE)      AS std_cost_original,
  TRY_CAST(ext_margin_originalcurrency AS DOUBLE)    AS ext_margin_original,
  NULLIF(TRIM(CAST(description AS VARCHAR)), '')     AS description,
  NULLIF(TRIM(CAST(emt_supplier AS VARCHAR)), '')    AS emt_supplier,
  NULLIF(TRIM(CAST(emt_supplier2 AS VARCHAR)), '')   AS emt_supplier2,
  NULLIF(TRIM(CAST(emt_type AS VARCHAR)), '')        AS emt_type,
  NULLIF(TRIM(CAST(remarks AS VARCHAR)), '')         AS remarks,
  TRY_CAST(qty_ordered AS BIGINT)                    AS qty_ordered,
  TRY_CAST(quantity_shipped AS BIGINT)               AS quantity_shipped,
  TRY_CAST(qty_invoiced AS BIGINT)                   AS qty_invoiced,
  NULLIF(TRIM(CAST(entered_by AS VARCHAR)), '')      AS entered_by,
  NULLIF(TRIM(CAST(category AS VARCHAR)), '')        AS category,
  TRY_CAST(exch_rates AS DOUBLE)                     AS exch_rates,
  NULLIF(TRIM(CAST(domain AS VARCHAR)), '')          AS domain,
  NULLIF(TRIM(CAST(currency_original AS VARCHAR)), '') AS currency_original,
  ? AS load_run_id,
  CURRENT_TIMESTAMP AS loaded_at
FROM v_raw_backlog
"""


_FACT_GL_SQL = r"""
SELECT
  ? AS report_period,
  TRY_CAST(date AS DATE)                             AS date,
  NULLIF(TRIM(CAST(account_code AS VARCHAR)), '')    AS account_code,
  NULLIF(TRIM(CAST(description AS VARCHAR)), '')     AS description,
  TRY_CAST(debit AS DOUBLE)                          AS debit,
  TRY_CAST(credit AS DOUBLE)                         AS credit,
  NULLIF(TRIM(CAST(reference AS VARCHAR)), '')       AS reference,
  ? AS period,
  NULLIF(TRIM(CAST(journal_type AS VARCHAR)), '')    AS journal_type,
  ? AS load_run_id,
  CURRENT_TIMESTAMP AS loaded_at
FROM v_raw_gl
WHERE TRIM(CAST(account_code AS VARCHAR)) <> ''
"""


# ---------------------------------------------------------------------------
# Misship ledger
# ---------------------------------------------------------------------------

def _misship_df_to_ledger_rows(
    df: pd.DataFrame,
    period: str,
    run_id: str,
) -> pd.DataFrame:
    """Convert raw misship.xlsx DataFrame to fact_misship_ledger rows."""
    if df is None or df.empty:
        return pd.DataFrame(columns=[
            "report_period", "invoice_number", "domain", "original_inv_yyyymm",
            "effective_inv_yyyymm", "origin_period", "deferred_to_period",
            "reason", "notes", "source_month_yyyymm", "load_run_id", "loaded_at",
        ])

    df = df.copy()
    df.columns = [str(c).strip().lower() for c in df.columns]

    def col(name: str) -> pd.Series:
        # Try exact then suffix/prefix-match the normalised name
        target = name.strip().lower()
        for c in df.columns:
            if c == target:
                return df[c]
        # Common alias: invoice_number, invoice_no, etc
        for c in df.columns:
            if target in c:
                return df[c]
        return pd.Series([None] * len(df))

    inv = col("invoice_number").fillna("").astype(str).str.strip().str.upper()
    eff_raw = col("effective_month").fillna("").astype(str).str.strip()
    dom = col("domain").fillna("").astype(str).str.strip().str.upper()
    orig_raw = col("original_month").fillna("").astype(str).str.strip()
    reason = col("reason").fillna("").astype(str).str.strip()
    notes = col("notes").fillna("").astype(str).str.strip()

    def _to_yyyy_mm(s: str) -> str:
        s = (s or "").strip()
        if not s:
            return ""
        # YYYY-MM
        if len(s) == 7 and s[4] == "-":
            return s
        # YYYYMM
        if len(s) == 6 and s.isdigit():
            return f"{s[:4]}-{s[4:]}"
        return ""

    eff = eff_raw.map(_to_yyyy_mm)
    orig = orig_raw.map(_to_yyyy_mm)
    # If original is blank, default to the load period
    orig = orig.where(orig != "", period)

    period_yyyymm = period.replace("-", "")
    out = pd.DataFrame({
        "report_period":         period,
        "invoice_number":        inv,
        "domain":                dom,
        "original_inv_yyyymm":   orig,
        "effective_inv_yyyymm":  eff,
        "origin_period":         orig,
        "deferred_to_period":    eff,
        "reason":                reason,
        "notes":                 notes,
        "source_month_yyyymm":   period_yyyymm,
        "load_run_id":           run_id,
        "loaded_at":             datetime.now(),
    })
    # Drop blank invoices
    out = out[out["invoice_number"] != ""].reset_index(drop=True)
    return out


# ---------------------------------------------------------------------------
# Result container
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


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def load_period(
    period: str,
    config: PipelineConfig | dict,
    *,
    update_mappings: bool = True,
    dry_run: bool = False,
) -> LoadResult:
    """
    Load a single reporting period into the warehouse.

    Args:
        period: 'YYYY-MM'.
        config: PipelineConfig or legacy dict.
        update_mappings: When True (default), apply SCD diff for every mapping
            file under mappings/current/.  When False, only the fact tables
            are rewritten.
        dry_run: When True, all changes are rolled back at the end.

    Returns:
        LoadResult — counts + SCD stats + audit info.
    """
    run_id = str(uuid.uuid4())
    started_at = datetime.now()
    result = LoadResult(run_id=run_id, period=period)

    cfg_dict = config.to_dict() if hasattr(config, "to_dict") else config
    paths = cfg_dict.get("paths", {})
    mappings_dir = Path(paths.get("mappings_current_dir", "mappings/current"))

    logger.info("load_period %s: run_id=%s mappings_dir=%s", period, run_id, mappings_dir)

    with warehouse.connect() as conn:
        # Ensure schema is up-to-date for new installs / dev resets
        warehouse.init_schema(conn)
        warehouse.assert_writable(conn, period)

        # ------------------------------------------------------------------
        # 1. Prepare DataFrames
        # ------------------------------------------------------------------
        df_dict = prepare_data(period, config)

        # Register raw DataFrames as DuckDB views
        conn.register("v_raw_revenue",   df_dict["revenue"])
        conn.register("v_raw_backlog",   df_dict["backlog"])
        conn.register("v_raw_gl",        df_dict["gl"])
        conn.register("v_raw_item_cost", df_dict["item_cost"])

        # ------------------------------------------------------------------
        # 2. Reference lookups (non-SCD)
        # ------------------------------------------------------------------
        _register_reference_lookups(conn, mappings_dir)
        _register_fx_rates(conn, mappings_dir)

        # ------------------------------------------------------------------
        # 3. Begin transaction
        # ------------------------------------------------------------------
        conn.execute("BEGIN TRANSACTION")
        try:
            # 3a. SCD diff for each mapping (if requested)
            if update_mappings:
                for spec in _MAPPING_REGISTRY:
                    src_path = mappings_dir / spec.filename
                    if src_path.exists():
                        result.sha256_inputs[spec.filename] = _sha256_file(src_path)
                    stats = _apply_scd_diff(conn, spec, period, mappings_dir)
                    result.scd_stats.append(stats)
                # site_mapping has no current file — log info
                site_path = mappings_dir / "site_mapping.xlsx"
                if not site_path.exists():
                    logger.info("SCD: dim_site_mapping — no current file, skipped")

            # 3b. fact_revenue
            del_rev = conn.execute(
                "DELETE FROM fact_revenue WHERE report_period = ?", [period]
            )
            result.rows_deleted["fact_revenue"] = (
                del_rev.fetchone()[0] if del_rev.description else 0
            )
            # Replace literal @period macro before binding
            rev_sql = _FACT_REVENUE_SQL.replace("@period", "?")
            rev_params = [period, period, period, run_id]  # 1 for excluded, 1 for map_item_cost(2x), 1 for select run_id
            # Actually count: 2 occurrences of @period replaced. Let's count concretely.
            # Determine actual @period occurrences:
            n_at_period = _FACT_REVENUE_SQL.count("@period")
            rev_params = [period] * n_at_period + [period, run_id]
            conn.execute(
                f"INSERT INTO fact_revenue SELECT * FROM ({rev_sql})",
                rev_params,
            )
            inserted = conn.execute(
                "SELECT COUNT(*) FROM fact_revenue WHERE report_period = ?", [period]
            ).fetchone()[0]
            result.rows_inserted["fact_revenue"] = inserted

            # 3c. fact_backlog
            conn.execute("DELETE FROM fact_backlog WHERE report_period = ?", [period])
            conn.execute(
                f"INSERT INTO fact_backlog SELECT * FROM ({_FACT_BACKLOG_SQL})",
                [period, run_id],
            )
            result.rows_inserted["fact_backlog"] = conn.execute(
                "SELECT COUNT(*) FROM fact_backlog WHERE report_period = ?", [period]
            ).fetchone()[0]

            # 3d. fact_gl
            conn.execute("DELETE FROM fact_gl WHERE report_period = ?", [period])
            conn.execute(
                f"INSERT INTO fact_gl SELECT * FROM ({_FACT_GL_SQL})",
                [period, period, run_id],
            )
            result.rows_inserted["fact_gl"] = conn.execute(
                "SELECT COUNT(*) FROM fact_gl WHERE report_period = ?", [period]
            ).fetchone()[0]

            # 3e. fact_misship_ledger
            ledger_df = _misship_df_to_ledger_rows(df_dict["misship"], period, run_id)
            conn.execute(
                "DELETE FROM fact_misship_ledger WHERE source_month_yyyymm = ?",
                [period.replace("-", "")],
            )
            if not ledger_df.empty:
                conn.register("v_misship_rows", ledger_df)
                conn.execute("INSERT INTO fact_misship_ledger SELECT * FROM v_misship_rows")
                conn.unregister("v_misship_rows")
            result.rows_inserted["fact_misship_ledger"] = conn.execute(
                "SELECT COUNT(*) FROM fact_misship_ledger WHERE source_month_yyyymm = ?",
                [period.replace("-", "")],
            ).fetchone()[0]

            # 3f. Affected periods — conservative simplification per Phase 3 spec:
            # rebuild adjusted for {current_period} ∪ all distinct origin_period
            # and deferred_to_period values present in the ledger AFTER this load.
            # This may over-rebuild compared to a precise delta computation, but
            # it is always correct: any (origin, deferred_to) combination that
            # currently exists in the ledger could have shifted, so every such
            # period needs a fresh adjusted projection.
            result.affected_periods.add(period)
            ledger_periods = conn.execute(
                """
                SELECT DISTINCT p FROM (
                  SELECT origin_period      AS p FROM fact_misship_ledger
                  UNION
                  SELECT deferred_to_period AS p FROM fact_misship_ledger
                ) WHERE p IS NOT NULL AND TRIM(p) <> ''
                """
            ).fetchall()
            for (p_val,) in ledger_periods:
                result.affected_periods.add(str(p_val).strip())

            # 3g. control_period UPSERT
            existing = conn.execute(
                "SELECT status FROM control_period WHERE report_period = ?",
                [period],
            ).fetchone()
            current_status = existing[0] if existing else "EMPTY"
            new_status = current_status if current_status == "FINAL" else "DRAFT"
            ctrl_rev = conn.execute(
                "SELECT COALESCE(SUM(ext_inv_val), 0) FROM fact_revenue WHERE report_period = ?",
                [period],
            ).fetchone()[0]
            ctrl_gl = conn.execute(
                "SELECT COALESCE(SUM(COALESCE(debit, 0) - COALESCE(credit, 0)), 0) "
                "FROM fact_gl WHERE report_period = ?",
                [period],
            ).fetchone()[0]
            mapping_sha_json = json.dumps(result.sha256_inputs, sort_keys=True)
            now = datetime.now()
            if existing:
                conn.execute(
                    """
                    UPDATE control_period
                       SET status = ?,
                           last_load_run_id = ?,
                           control_total_revenue = ?,
                           control_total_gl = ?,
                           updated_at = ?
                     WHERE report_period = ?
                    """,
                    [new_status, run_id, float(ctrl_rev), float(ctrl_gl), now, period],
                )
            else:
                conn.execute(
                    """
                    INSERT INTO control_period
                      (report_period, status, last_load_run_id,
                       control_total_revenue, control_total_gl, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    [period, new_status, run_id, float(ctrl_rev), float(ctrl_gl), now],
                )

            # 3h. audit_run INSERT
            total_deleted = sum(result.rows_deleted.values()) or 0
            total_inserted = sum(result.rows_inserted.values())
            conn.execute(
                """
                INSERT INTO audit_run
                  (run_id, report_period, run_type, started_at, ended_at,
                   rows_deleted, rows_inserted, sha256_inputs_json, notes)
                VALUES (?, ?, 'load', ?, CURRENT_TIMESTAMP, ?, ?, ?, ?)
                """,
                [
                    run_id, period, started_at,
                    total_deleted, total_inserted, mapping_sha_json,
                    f"affected_periods={sorted(result.affected_periods)}",
                ],
            )

            if dry_run:
                logger.info("dry_run=True — rolling back")
                conn.execute("ROLLBACK")
            else:
                conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

        # ------------------------------------------------------------------
        # Phase 3: rebuild fact_revenue_adjusted for every affected period.
        # Runs OUTSIDE the load transaction — rebuild_adjusted manages its
        # own per-period transactions and writes its own audit_run rows.
        # Allowed on FINAL periods (adjusted is derived).
        # ------------------------------------------------------------------
        if not dry_run:
            logger.info(
                "rebuild_adjusted for periods: %s",
                sorted(result.affected_periods),
            )
            adjusted_results = rebuild_adjusted(
                conn,
                sorted(result.affected_periods),
                triggered_by_run_id=run_id,
            )
            for p, counts in adjusted_results.items():
                key = f"fact_revenue_adjusted[{p}]"
                result.rows_inserted[key] = counts["inserted"]
                result.rows_deleted[key] = counts["deleted"]
        else:
            logger.info(
                "dry_run=True — skipping rebuild_adjusted for %s",
                sorted(result.affected_periods),
            )

    return result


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

    print(f"\nload_period {args.period} — run_id={result.run_id}")
    print("rows_inserted:")
    for tbl, n in result.rows_inserted.items():
        print(f"  {tbl:<40s} {n:>10,d}")
    print("scd:")
    for s in result.scd_stats:
        print(f"  {s.table:<26s} inserted={s.inserted} changed={s.updated_attrs} "
              f"closed_missing={s.closed_missing} in_place={s.in_place_updated} noop={s.noop}")
    print(f"affected_periods (Phase 3 stub): {sorted(result.affected_periods)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
