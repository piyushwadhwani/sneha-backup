"""Item Group Pipeline — SQLMesh edition
-----------------------------------------
Builds the item-group enrichment models using SQLMesh + DuckDB and prints
the quality-check summary: how many rows per file have a NULL item_group_new
(i.e. the PC value was not found in ItemGroupMapping).

Model DAG:
  stg_hsiocfc_revenue  ──┐
  stg_hsiochn_revenue  ──┤─► revenue_item_group_enriched ──► item_group_qc
  map_item_group       ──┘

Usage:
    python src/item_group_pipeline_sqlmesh.py --month 2026-04
    python src/item_group_pipeline_sqlmesh.py --month 2026-04 --sheet Sheet1
    python src/item_group_pipeline_sqlmesh.py --month 2026-04 --raw-temp-dir data/raw_temp
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import duckdb

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MONTH_RE = re.compile(r"^\d{4}-\d{2}$")

REVENUE_FILES = {
    "HSIOCFC": "HSIOCFC_REVENUE.xlsx",
    "HSIOCHN": "HSIOCHN_REVENUE.xlsx",
}

SQLMESH_PROJECT = Path(__file__).resolve().parent / "sqlmesh_project"

# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------


def _sql_str(value: str) -> str:
    """Return a safely-escaped DuckDB string literal."""
    return "'" + value.replace("'", "''") + "'"


def _raw_temp_folder(month: str, raw_temp_dir: str) -> Path:
    year, month_num = month.split("-")
    return Path(raw_temp_dir) / year / month_num


def _resolve_item_group_mapping(month: str) -> Path:
    """Snapshot first, current folder fallback."""
    year, month_num = month.split("-")
    snapshot = Path("mappings") / "snapshots" / year / month_num / "ItemGroupMapping.xlsx"
    if snapshot.exists():
        return snapshot
    current = Path("mappings") / "current" / "ItemGroupMapping.xlsx"
    if current.exists():
        return current
    raise FileNotFoundError(
        "ItemGroupMapping.xlsx not found.\n"
        f"  Snapshot : {snapshot}\n"
        f"  Current  : {current}"
    )


# ---------------------------------------------------------------------------
# SQL model definitions (inlined — mirrors the .sql files in sqlmesh_project)
# ---------------------------------------------------------------------------

def _sql_stg_hsiocfc(path: str, sheet: str) -> str:
    return f"""
    CREATE OR REPLACE TABLE stg_hsiocfc_revenue AS
    SELECT
      NULLIF(TRIM("INV_YYYYMM"),                    '') AS inv_yyyymm,
      NULLIF(TRIM("Inv Date"),                      '') AS inv_date,
      NULLIF(TRIM("ORD_YYYYMM"),                    '') AS ord_yyyymm,
      NULLIF(TRIM("Ord Date"),                      '') AS ord_date,
      NULLIF(TRIM("EndCust"),                       '') AS end_cust,
      NULLIF(TRIM("Bill To"),                       '') AS bill_to,
      NULLIF(TRIM("Customer Name"),                 '') AS customer_name,
      NULLIF(TRIM("Cust Type"),                     '') AS cust_type,
      NULLIF(TRIM("Order Line"),                    '') AS order_line,
      NULLIF(TRIM("Sales Order"),                   '') AS sales_order,
      NULLIF(TRIM("Line"),                          '') AS line,
      NULLIF(TRIM("Customer PO"),                   '') AS customer_po,
      NULLIF(TRIM("Ord_Type"),                      '') AS ord_type,
      NULLIF(TRIM("Invoice Number"),                '') AS invoice_number,
      NULLIF(TRIM("PC"),                            '') AS pc,
      NULLIF(TRIM("PG"),                            '') AS pg,
      NULLIF(TRIM("Item Group"),                    '') AS item_group,
      NULLIF(TRIM("Item Number"),                   '') AS item_number,
      NULLIF(TRIM("PN_NoHyphen"),                   '') AS pn_no_hyphen,
      NULLIF(TRIM("Customer Item"),                 '') AS customer_item,
      NULLIF(TRIM("Qty Invoiced"),                  '') AS qty_invoiced,
      NULLIF(TRIM("Ext Inv Val(USD)"),              '') AS ext_inv_val_usd,
      NULLIF(TRIM("ShipTo"),                        '') AS ship_to,
      NULLIF(TRIM("ShipToCust"),                    '') AS ship_to_cust,
      NULLIF(TRIM("Shipto Country"),                '') AS ship_to_country,
      NULLIF(TRIM("ShipTo City"),                   '') AS ship_to_city,
      NULLIF(TRIM("Price(USD)"),                    '') AS price_usd,
      NULLIF(TRIM("Std Cost(USD)"),                 '') AS std_cost_usd,
      NULLIF(TRIM("EXT GM(USD)"),                   '') AS ext_gm_usd,
      NULLIF(TRIM("Ext Inv Val(OriginalCurrency)"), '') AS ext_inv_val_orig,
      NULLIF(TRIM("Price(OriginalCurrency)"),       '') AS price_orig,
      NULLIF(TRIM("Std Cost(OriginalCurrency)"),    '') AS std_cost_orig,
      NULLIF(TRIM("EXT GM(OriginalCurrency)"),      '') AS ext_gm_orig,
      NULLIF(TRIM("Description"),                   '') AS description,
      NULLIF(TRIM("Site"),                          '') AS site,
      NULLIF(TRIM("EMT Supplier"),                  '') AS emt_supplier,
      NULLIF(TRIM("EMT_SUPPLIER2"),                 '') AS emt_supplier2,
      NULLIF(TRIM("EMT Type"),                      '') AS emt_type,
      NULLIF(TRIM("User ID"),                       '') AS user_id,
      NULLIF(TRIM("Item Added"),                    '') AS item_added,
      NULLIF(TRIM("Design Group"),                  '') AS design_group,
      NULLIF(TRIM("Remarks"),                       '') AS remarks,
      NULLIF(TRIM("Exch Rates"),                    '') AS exch_rates,
      NULLIF(TRIM("Domain"),                        '') AS domain,
      NULLIF(TRIM("Currency(Original)"),            '') AS currency_original,
      'HSIOCFC_REVENUE'                                 AS source_file
    FROM read_xlsx({_sql_str(path)}, header=True, sheet={_sql_str(sheet)}, all_varchar=True)
    """


def _sql_stg_hsiochn(path: str, sheet: str) -> str:
    return f"""
    CREATE OR REPLACE TABLE stg_hsiochn_revenue AS
    SELECT
      NULLIF(TRIM("INV_YYYYMM"),                    '') AS inv_yyyymm,
      NULLIF(TRIM("Inv Date"),                      '') AS inv_date,
      NULLIF(TRIM("ORD_YYYYMM"),                    '') AS ord_yyyymm,
      NULLIF(TRIM("Ord Date"),                      '') AS ord_date,
      NULLIF(TRIM("EndCust"),                       '') AS end_cust,
      NULLIF(TRIM("Bill To"),                       '') AS bill_to,
      NULLIF(TRIM("Customer Name"),                 '') AS customer_name,
      NULLIF(TRIM("Cust Type"),                     '') AS cust_type,
      NULLIF(TRIM("Order Line"),                    '') AS order_line,
      NULLIF(TRIM("Sales Order"),                   '') AS sales_order,
      NULLIF(TRIM("Line"),                          '') AS line,
      NULLIF(TRIM("Customer PO"),                   '') AS customer_po,
      NULLIF(TRIM("Ord_Type"),                      '') AS ord_type,
      NULLIF(TRIM("Invoice Number"),                '') AS invoice_number,
      NULLIF(TRIM("PC"),                            '') AS pc,
      NULLIF(TRIM("PG"),                            '') AS pg,
      NULLIF(TRIM("Item Group"),                    '') AS item_group,
      NULLIF(TRIM("Item Number"),                   '') AS item_number,
      NULLIF(TRIM("PN_NoHyphen"),                   '') AS pn_no_hyphen,
      NULLIF(TRIM("Customer Item"),                 '') AS customer_item,
      NULLIF(TRIM("Qty Invoiced"),                  '') AS qty_invoiced,
      NULLIF(TRIM("Ext Inv Val(USD)"),              '') AS ext_inv_val_usd,
      NULLIF(TRIM("ShipTo"),                        '') AS ship_to,
      NULLIF(TRIM("ShipToCust"),                    '') AS ship_to_cust,
      NULLIF(TRIM("Shipto Country"),                '') AS ship_to_country,
      NULLIF(TRIM("ShipTo City"),                   '') AS ship_to_city,
      NULLIF(TRIM("Price(USD)"),                    '') AS price_usd,
      NULLIF(TRIM("Std Cost(USD)"),                 '') AS std_cost_usd,
      NULLIF(TRIM("EXT GM(USD)"),                   '') AS ext_gm_usd,
      NULLIF(TRIM("Ext Inv Val(OriginalCurrency)"), '') AS ext_inv_val_orig,
      NULLIF(TRIM("Price(OriginalCurrency)"),       '') AS price_orig,
      NULLIF(TRIM("Std Cost(OriginalCurrency)"),    '') AS std_cost_orig,
      NULLIF(TRIM("EXT GM(OriginalCurrency)"),      '') AS ext_gm_orig,
      NULLIF(TRIM("Description"),                   '') AS description,
      NULLIF(TRIM("Site"),                          '') AS site,
      NULLIF(TRIM("EMT Supplier"),                  '') AS emt_supplier,
      NULLIF(TRIM("EMT_SUPPLIER2"),                 '') AS emt_supplier2,
      NULLIF(TRIM("EMT Type"),                      '') AS emt_type,
      NULLIF(TRIM("User ID"),                       '') AS user_id,
      NULLIF(TRIM("Item Added"),                    '') AS item_added,
      NULLIF(TRIM("Design Group"),                  '') AS design_group,
      NULLIF(TRIM("Remarks"),                       '') AS remarks,
      NULLIF(TRIM("Exch Rates"),                    '') AS exch_rates,
      NULLIF(TRIM("Domain"),                        '') AS domain,
      NULLIF(TRIM("Currency(Original)"),            '') AS currency_original,
      'HSIOCHN_REVENUE'                                 AS source_file
    FROM read_xlsx({_sql_str(path)}, header=True, sheet={_sql_str(sheet)}, all_varchar=True)
    """


def _sql_map_item_group(path: str, sheet: str) -> str:
    return f"""
    CREATE OR REPLACE TABLE map_item_group AS
    SELECT DISTINCT
      NULLIF(TRIM("PC"),        '') AS pc,
      NULLIF(TRIM("PG"),        '') AS pg_mapped,
      NULLIF(TRIM("ItemGroup"), '') AS item_group_mapped
    FROM read_xlsx({_sql_str(path)}, header=True, sheet={_sql_str(sheet)}, all_varchar=True)
    WHERE NULLIF(TRIM("PC"), '') IS NOT NULL
    """


_SQL_REVENUE_ITEM_GROUP_ENRICHED = """
    CREATE OR REPLACE TABLE revenue_item_group_enriched AS
    WITH combined AS (
      SELECT * FROM stg_hsiocfc_revenue
      UNION ALL
      SELECT * FROM stg_hsiochn_revenue
    )
    SELECT
      c.source_file,
      c.inv_yyyymm,
      c.inv_date,
      c.end_cust,
      c.bill_to,
      c.customer_name,
      c.cust_type,
      c.sales_order,
      c.line,
      c.customer_po,
      c.ord_type,
      c.invoice_number,
      c.pc                                                     AS pc,
      c.pg                                                     AS pg_original,
      c.item_group                                             AS item_group_original,
      m.pg_mapped                                              AS pg_new,
      m.item_group_mapped                                      AS item_group_new,
      CASE
        WHEN m.pc IS NOT NULL THEN 'MAPPED'
        WHEN c.pc IS NULL     THEN 'NO_PC'
        ELSE                       'UNMAPPED'
      END                                                      AS item_group_mapping_status,
      c.item_number,
      c.pn_no_hyphen,
      c.qty_invoiced,
      c.ext_inv_val_usd,
      c.ship_to,
      c.ship_to_country,
      c.site,
      c.domain,
      c.currency_original,
      CURRENT_TIMESTAMP                                        AS loaded_at
    FROM combined c
    LEFT JOIN map_item_group m ON c.pc = m.pc
"""

_SQL_ITEM_GROUP_QC = """
    CREATE OR REPLACE TABLE item_group_qc AS
    SELECT
      source_file,
      pc,
      item_group_mapping_status,
      COUNT(*)                                           AS row_count,
      COUNT(*) FILTER (WHERE item_group_new IS NULL)     AS null_item_group_count,
      COUNT(*) FILTER (WHERE item_group_new IS NOT NULL) AS mapped_item_group_count
    FROM revenue_item_group_enriched
    GROUP BY source_file, pc, item_group_mapping_status
    ORDER BY source_file, null_item_group_count DESC, pc
"""


# ---------------------------------------------------------------------------
# Pipeline runner
# ---------------------------------------------------------------------------


def run_pipeline(
    month: str,
    raw_temp_dir: str = "data/raw_temp",
    sheet: str = "Sheet1",
) -> None:
    if not MONTH_RE.fullmatch(month):
        raise ValueError(f"Month must be in YYYY-MM format, got: {month!r}")

    folder = _raw_temp_folder(month, raw_temp_dir)
    if not folder.exists():
        raise FileNotFoundError(f"Raw temp folder not found: {folder}")

    mapping_path = _resolve_item_group_mapping(month)

    cfc_path = folder / REVENUE_FILES["HSIOCFC"]
    chn_path = folder / REVENUE_FILES["HSIOCHN"]

    present = {k: (folder / v).exists() for k, v in REVENUE_FILES.items()}
    if not any(present.values()):
        raise FileNotFoundError(
            f"No revenue files found in {folder}.\n"
            f"  Expected: {', '.join(REVENUE_FILES.values())}"
        )

    print(f"Month              : {month}")
    print(f"Raw temp folder    : {folder}")
    print(f"ItemGroupMapping   : {mapping_path}")
    print(f"Sheet              : {sheet}")
    for key, filename in REVENUE_FILES.items():
        status = "found" if present[key] else "MISSING — will skip"
        print(f"  {filename:<30}: {status}")
    print()

    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial;")

    # ------------------------------------------------------------------
    # Stage 1 — Load staging models
    # ------------------------------------------------------------------
    print("Stage 1: Loading staging models")

    if present["HSIOCFC"]:
        con.execute(_sql_stg_hsiocfc(str(cfc_path.resolve()), sheet))
        rows = con.execute("SELECT COUNT(*) FROM stg_hsiocfc_revenue").fetchone()[0]
        print(f"  stg_hsiocfc_revenue : {rows:>8,} rows")
    else:
        # Empty table with same schema so the UNION ALL still works
        con.execute(
            _sql_stg_hsiocfc(str(chn_path.resolve()), sheet).replace(
                "'HSIOCFC_REVENUE'", "'HSIOCFC_REVENUE'"
            )
        )
        con.execute("DELETE FROM stg_hsiocfc_revenue")
        print("  stg_hsiocfc_revenue : SKIPPED (file not found)")

    if present["HSIOCHN"]:
        con.execute(_sql_stg_hsiochn(str(chn_path.resolve()), sheet))
        rows = con.execute("SELECT COUNT(*) FROM stg_hsiochn_revenue").fetchone()[0]
        print(f"  stg_hsiochn_revenue : {rows:>8,} rows")
    else:
        con.execute(
            _sql_stg_hsiochn(str(cfc_path.resolve()), sheet).replace(
                "'HSIOCHN_REVENUE'", "'HSIOCHN_REVENUE'"
            )
        )
        con.execute("DELETE FROM stg_hsiochn_revenue")
        print("  stg_hsiochn_revenue : SKIPPED (file not found)")

    con.execute(_sql_map_item_group(str(mapping_path.resolve()), sheet))
    mapping_rows = con.execute("SELECT COUNT(*) FROM map_item_group").fetchone()[0]
    print(f"  map_item_group      : {mapping_rows:>8,} distinct PC entries")
    print()

    # ------------------------------------------------------------------
    # Stage 2 — Intermediate: enrich
    # ------------------------------------------------------------------
    print("Stage 2: Building revenue_item_group_enriched")
    con.execute(_SQL_REVENUE_ITEM_GROUP_ENRICHED)
    total = con.execute("SELECT COUNT(*) FROM revenue_item_group_enriched").fetchone()[0]
    print(f"  revenue_item_group_enriched: {total:,} rows")
    print()

    # ------------------------------------------------------------------
    # Stage 3 — Mart: QC table
    # ------------------------------------------------------------------
    print("Stage 3: Building item_group_qc")
    con.execute(_SQL_ITEM_GROUP_QC)
    print()

    # ------------------------------------------------------------------
    # Quality Check Summary
    # ------------------------------------------------------------------
    _print_qc_summary(con)

    con.close()


def _print_qc_summary(con: duckdb.DuckDBPyConnection) -> None:
    width = 64

    print("=" * width)
    print("  QUALITY CHECK SUMMARY — Item Group Mapping (SQLMesh)")
    print("=" * width)

    # Total rows per file
    file_totals = con.execute(
        """
        SELECT source_file, SUM(row_count) AS total
        FROM item_group_qc
        GROUP BY source_file
        ORDER BY source_file
        """
    ).fetchall()

    grand_total = 0
    grand_null = 0

    for source_file, total in file_totals:
        null_count = con.execute(
            """
            SELECT COALESCE(SUM(null_item_group_count), 0)
            FROM item_group_qc
            WHERE source_file = ?
            """,
            [source_file],
        ).fetchone()[0]

        mapped_count = total - null_count
        pct_null = (null_count / total * 100) if total > 0 else 0.0

        # Rows where PC itself was blank/null
        no_pc = con.execute(
            """
            SELECT COALESCE(SUM(row_count), 0)
            FROM item_group_qc
            WHERE source_file = ? AND item_group_mapping_status = 'NO_PC'
            """,
            [source_file],
        ).fetchone()[0]

        # Top unmapped PC values (status = UNMAPPED)
        unmapped_pcs = con.execute(
            """
            SELECT pc, SUM(null_item_group_count) AS cnt
            FROM item_group_qc
            WHERE source_file = ? AND item_group_mapping_status = 'UNMAPPED'
            GROUP BY pc
            ORDER BY cnt DESC
            LIMIT 20
            """,
            [source_file],
        ).fetchall()

        print(f"\n  File  : {source_file}")
        print(f"  {'Total rows':<28}: {total:>8,}")
        print(f"  {'Mapped (item_group_new set)':<28}: {mapped_count:>8,}")
        print(f"  {'item_group_new NULL':<28}: {null_count:>8,}  ({pct_null:.1f}%)")
        if no_pc > 0:
            print(f"  {'  of which blank/null PC':<28}: {no_pc:>8,}")

        if unmapped_pcs:
            print(f"\n  PC values not in ItemGroupMapping:")
            print(f"  {'PC Value':<24} {'Rows':>8}")
            print(f"  {'-' * 24} {'-' * 8}")
            for pc_val, cnt in unmapped_pcs:
                print(f"  {str(pc_val):<24} {cnt:>8,}")

        grand_total += total
        grand_null += null_count

    if len(file_totals) > 1:
        grand_matched = grand_total - grand_null
        grand_pct = (grand_null / grand_total * 100) if grand_total > 0 else 0.0
        print(f"\n{'─' * width}")
        print(f"  COMBINED TOTAL")
        print(f"  {'Total rows':<28}: {grand_total:>8,}")
        print(f"  {'Mapped (item_group_new set)':<28}: {grand_matched:>8,}")
        print(f"  {'item_group_new NULL':<28}: {grand_null:>8,}  ({grand_pct:.1f}%)")

    print()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "SQLMesh-based Item Group pipeline: enrich HSIOCFC/HSIOCHN revenue "
            "with ItemGroupMapping and report NULL item_group_new counts."
        )
    )
    parser.add_argument(
        "--month",
        required=True,
        metavar="YYYY-MM",
        help="Reporting month, e.g. 2026-04",
    )
    parser.add_argument(
        "--raw-temp-dir",
        default="data/raw_temp",
        metavar="DIR",
        help="Root raw_temp directory (default: data/raw_temp)",
    )
    parser.add_argument(
        "--sheet",
        default="Sheet1",
        metavar="SHEET",
        help="Excel sheet name to read from source files (default: Sheet1)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    try:
        run_pipeline(
            month=args.month,
            raw_temp_dir=args.raw_temp_dir,
            sheet=args.sheet,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
