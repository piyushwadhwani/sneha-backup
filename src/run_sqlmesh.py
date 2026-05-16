"""
SQLMesh orchestration adapter.

Purpose
-------
This module is the adapter between the existing pipeline (run.py → run_transform)
and the SQLMesh/DuckDB transformation layer.

It replaces run_transform() from transform.py and is imported by run.py with:

    from src.run_sqlmesh import run_sqlmesh_transform as run_transform

Flow
----
1. Call prepare_data.prepare() to convert raw Excel → normalised Parquet.
2. Configure SQLMesh with a month-specific DuckDB file and variable overrides.
3. Run ctx.plan(auto_apply=True) to materialise all models.
4. Open the resulting DuckDB file and create compatibility views in the
   default schema so export.py can access curated tables by plain name.
5. Build and return a TransformResult compatible with export.py.
6. Build cumulative (YTD) tables using the shared logic in transform.py.

Compatibility
-------------
The returned TransformResult is identical in structure to what transform.py
returns, so export.py and report.py need no changes.

Environment variables / config
-------------------------------
All runtime paths and parameters come from the pipeline config dict, never
from hardcoded values.  SQLMesh variables are passed via the Config object,
not via OS environment variables.

SQLMesh state
-------------
SQLMesh stores its plan state in the same DuckDB file that holds the model
tables (data/transform/YYYY/MM/sqlmesh.db).  A fresh run for the same month
will re-apply all FULL-kind models.  Delete the .db file to force a clean run.
"""
from __future__ import annotations

import logging
import sys
import types
from pathlib import Path
from typing import Any

import duckdb

# SQLMesh's analytics wrapper imports sqlmesh.magics at plan() time, which pulls
# in IPython's magic_arguments.  That module uses argparse with union-type hints
# (bool | Iterable[str]) as the `type=` argument, which Python 3.12+ rejects.
# Registering a stub module prevents the broken import without affecting behaviour.
_magics_stub = types.ModuleType("sqlmesh.magics")
_magics_stub.__file__ = "<stub>"
sys.modules.setdefault("sqlmesh.magics", _magics_stub)

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from src.config_loader import load_settings
    from src.transform import (
        TransformResult,
        _coalesce_sum,
        _collect_unmapped_warnings,
        _register_table,
        _register_view,
        _safe_identifier,
        build_cumulative_tables,
    )
    from src.prepare_data import prepare as prepare_data
else:
    from .config_loader import load_settings
    from .transform import (
        TransformResult,
        _coalesce_sum,
        _collect_unmapped_warnings,
        _register_table,
        _register_view,
        _safe_identifier,
        build_cumulative_tables,
    )
    from .prepare_data import prepare as prepare_data

logger = logging.getLogger(__name__)

# Schema name SQLMesh uses when materialising models named "reporting_automation.*"
_SM_SCHEMA = "reporting_automation"

# Avoid collision with DuckDB catalog name derived from sqlmesh.db.
# SQLMesh defaults state schema to "sqlmesh", which becomes ambiguous when the
# attached catalog is also named "sqlmesh".
_SM_STATE_SCHEMA = "sqlmesh_state"

# Tables that export.py expects to find in the connection.
# curated_revenue is the stable export surface; it now selects from mart_sqldb.
# mart_sqldb is registered separately so tooling can query it directly.
_CURATED_TABLES = ["curated_revenue", "mart_sqldb"]

_CURATED_REVENUE_EXCEL_SELECT = """
SELECT
  "inv_yyyymm" AS "INV_YYYYMM",
  "inv date" AS "Inv Date",
  "ord_yyyymm" AS "ORD_YYYYMM",
  "ord date" AS "Ord Date",
  "endcust" AS "EndCust",
  "bill to" AS "Bill To",
  "name" AS "Name",
  "cust type" AS "Cust Type",
  "order icoe" AS "Order ICOe",
  "sales order" AS "Sales Order",
  "icoe" AS "ICOe",
  "customer po" AS "Customer PO",
  "ord_type" AS "Ord_Type",
  "invoice number" AS "Invoice Number",
  "pc" AS "PC",
  "pg" AS "PG",
  "item group" AS "Item Group",
  "item number" AS "Item Number",
  "pn_nohyphen" AS "PN_NoHyphen",
  "customer item" AS "Customer Item",
  "qty invoiced" AS "Qty Invoiced",
  "ext inv val" AS "Ext Inv Val",
  "shipto" AS "ShipTo",
  "shiptocust" AS "ShipToCust",
  "shipto country" AS "Shipto Country",
  "shipto city" AS "ShipTo City",
  "so price" AS "SO Price",
  "cost" AS "Cost",
  "ext gm" AS "EXT GM",
  "ext inv val(originalcurrency)" AS "Ext Inv Val(OriginalCurrency)",
  "price(originalcurrency)" AS "Price(OriginalCurrency)",
  "std cost(originalcurrency)" AS "Std Cost(OriginalCurrency)",
  "ext gm(originalcurrency)" AS "EXT GM(OriginalCurrency)",
  "description" AS "Description",
  "site" AS "Site",
  "emt supplier" AS "EMT Supplier",
  "emt_supplier2" AS "EMT_SUPPLIER2",
  "emt type" AS "EMT Type",
  "user id" AS "User ID",
  "item added" AS "Item Added",
  "design group" AS "Design Group",
  "remarks" AS "Remarks",
  "exch rates" AS "Exch Rates",
  "domain" AS "Domain",
  "currency(original)" AS "Currency(Original)",
  "consol sm$" AS "Consol SM$",
  "dm$" AS "DM$",
  "dl" AS "DL",
  "burden" AS "Burden",
  "landing" AS "Landing",
  "consol. cost" AS "Consol. Cost",
  "calc consol cost" AS "Calc Consol Cost",
  "calc sm" AS "Calc SM",
  "diff cost" AS "Diff Cost",
  "tor total" AS "TOR Total",
  "date booked" AS "Date Booked",
  "source" AS "Source",
  "oem re" AS "OEM Re",
  "billto cust name re" AS "Billto Cust Name RE",
  "channel" AS "Channel",
  "country re" AS "Country RE",
  "wh re" AS "WH RE",
  "prod series re" AS "Prod Series RE"
FROM {qualified}
"""

# Summary views/tables created as SQLMesh mart models
# _SUMMARY_VIEWS = [
#     "revenue_by_customer",
#     "revenue_by_product",
#     "revenue_by_region",
#     "gl_summary",
# ]

_SUMMARY_VIEWS = []


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _sqlmesh_available() -> bool:
    try:
        import sqlmesh  # noqa: F401
        return True
    except ImportError:
        return False


def _build_sm_variables(month: str, config: dict, prepared_dir: Path) -> dict[str, Any]:
    """Build the SQLMesh variable dict from the pipeline config."""
    transform_cfg = config.get("transform", {})
    return {
        "report_month":       month,
        "fx_rate":            float(transform_cfg.get("fx_rate", 1.35)),
        "EXCEL_DATA_SHEET":   str(transform_cfg.get("excel_data_sheet", "Sheet1")),
        # Absolute base dir used by the @prepared_path macro in staging models
        "PREPARED_DATA_DIR":  str(prepared_dir.resolve()),
    }


def _run_sqlmesh_plan(
    sm_project_path: Path,
    db_path: str,
    variables: dict[str, Any],
    skip_tests: bool = False,
) -> None:
    """
    Configure SQLMesh and run plan → apply for the 'prod' environment.

    Using Context() with a programmatic Config object means the DuckDB
    path and all file-path variables are injected at runtime, not hardcoded.
    """
    from sqlmesh import Context
    from sqlmesh.core.config import Config, GatewayConfig
    from sqlmesh.core.config.connection import DuckDBConnectionConfig

    sm_config = Config(
        gateways={
            "default": GatewayConfig(
                connection=DuckDBConnectionConfig(database=db_path),
                state_schema=_SM_STATE_SCHEMA,
            )
        },
        variables=variables,
        default_target_environment="prod",
    )

    ctx = Context(paths=[str(sm_project_path)], config=sm_config)
    try:
        logger.info("Running SQLMesh plan → apply (environment: prod)")
        ctx.plan(
            environment="prod",
            auto_apply=True,
            no_prompts=True,
            skip_tests=skip_tests,
        )
        logger.info("SQLMesh plan completed successfully")
    finally:
        ctx.close()


def _build_compatibility_views(con: duckdb.DuckDBPyConnection, result: TransformResult) -> None:
    """
    Create unqualified views (curated_revenue, etc.) in the default schema
    pointing to the schema-qualified SQLMesh tables, so export.py can use
    plain table names without changes.
    """
    for table in _CURATED_TABLES:
        qualified = f"{_SM_SCHEMA}.{table}"
        count_q = (
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_schema = ? AND table_name = ?"
        )
        rows = con.execute(count_q, [_SM_SCHEMA, table]).fetchone()
        if not rows or rows[0] == 0:
            result.warnings.append(
                f"SQLMesh did not materialise table '{qualified}'. "
                f"Check model SQL and variable bindings."
            )
            continue
        if table == "curated_revenue":
            con.execute(
                "CREATE OR REPLACE VIEW curated_revenue AS "
                + _CURATED_REVENUE_EXCEL_SELECT.format(qualified=qualified)
            )
        else:
            con.execute(f"CREATE OR REPLACE VIEW {table} AS SELECT * FROM {qualified}")
        _register_table(result, con, table)

    # Compatibility aliases expected by cumulative config keys
    if "curated_backlog" in result.table_names:
        con.execute("CREATE OR REPLACE VIEW curated_order_backlog AS SELECT * FROM curated_backlog")
        _register_view(result, "curated_order_backlog")
    if "curated_gl" in result.table_names:
        con.execute("CREATE OR REPLACE VIEW curated_gl_transactions AS SELECT * FROM curated_gl")
        _register_view(result, "curated_gl_transactions")


def _build_summary_views(con: duckdb.DuckDBPyConnection, result: TransformResult) -> None:
    """
    Expose the monthly summary mart tables as plain-name views for export.py.
    SQLMesh materialises these as reporting_automation.revenue_by_customer, etc.
    """
    for view in _SUMMARY_VIEWS:
        qualified = f"{_SM_SCHEMA}.{view}"
        check_q = (
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_schema = ? AND table_name = ?"
        )
        rows = con.execute(check_q, [_SM_SCHEMA, view]).fetchone()
        if rows and rows[0] > 0:
            con.execute(f"CREATE OR REPLACE VIEW {view} AS SELECT * FROM {qualified}")
            _register_view(result, view)


def _inspect_validation_tables(con: duckdb.DuckDBPyConnection, result: TransformResult) -> None:
    """
    Validation convention: any SQLMesh table named validation_* is a quality
    check result set. Empty means pass; rows mean the table needs inspection.
    """
    rows = con.execute(
        """
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = ?
          AND table_name LIKE 'validation\\_%' ESCAPE '\\'
        ORDER BY table_name
        """,
        [_SM_SCHEMA],
    ).fetchall()

    for (table_name,) in rows:
        safe_table = _safe_identifier(table_name)
        qualified = f"{_SM_SCHEMA}.{safe_table}"
        con.execute(
            f"CREATE OR REPLACE VIEW {safe_table} AS SELECT * FROM {qualified}"
        )
        _register_table(result, con, safe_table)

        row_count = result.row_counts.get(table_name, 0)
        if row_count <= 0:
            continue

        columns = {
            row[0]
            for row in con.execute(
                """
                SELECT column_name
                FROM information_schema.columns
                WHERE table_name = ?
                """,
                [table_name],
            ).fetchall()
        }
        sample_column = next(
            (
                col
                for col in ("missing_map_pc", "bill_to", "validation_key", "id")
                if col in columns
            ),
            None,
        )
        sample = None
        if sample_column:
            safe_sample_column = _safe_identifier(sample_column)
            sample = con.execute(
                f"""
                SELECT STRING_AGG(CAST({safe_sample_column} AS VARCHAR), ', ')
                FROM (
                  SELECT DISTINCT {safe_sample_column}
                  FROM {safe_table}
                  WHERE {safe_sample_column} IS NOT NULL
                  LIMIT 5
                ) s
                """
            ).fetchone()[0]
        sample_suffix = f" Sample keys: {sample}." if sample else ""
        result.warnings.append(
            f"{table_name}: {row_count} validation rows require inspection."
            f"{sample_suffix}"
        )


def _report_bill_to_exclusions(
    con: duckdb.DuckDBPyConnection,
    result: TransformResult,
    month: str,
) -> None:
    """
    Log Bill To exclusion row counts and write the excluded-rows audit CSV.

    Counts are derived by comparing stg_revenue_qad_all_domains_raw (before
    exclusion) against stg_revenue (after exclusion).  The validation table
    validation_excluded_bill_to_revenue holds the full detail rows.
    """
    import csv as _csv

    _RAW_TABLE   = f"{_SM_SCHEMA}.stg_revenue_qad_all_domains_raw"
    _FINAL_TABLE = f"{_SM_SCHEMA}.stg_revenue"
    _VAL_TABLE   = f"{_SM_SCHEMA}.validation_excluded_bill_to_revenue"
    _VAL_NAME    = "validation_excluded_bill_to_revenue"

    # --- row count stats ---
    try:
        raw_count = con.execute(f"SELECT COUNT(*) FROM {_RAW_TABLE}").fetchone()[0]
    except Exception:
        raw_count = None

    try:
        final_count = con.execute(f"SELECT COUNT(*) FROM {_FINAL_TABLE}").fetchone()[0]
    except Exception:
        final_count = None

    if raw_count is not None and final_count is not None:
        excluded_count = raw_count - final_count
        logger.info(
            "Bill To exclusion: %d raw rows → %d excluded → %d remaining",
            raw_count, excluded_count, final_count,
        )
        print(f"  [bill_to_exclude] Raw revenue rows before exclusion : {raw_count:,}")
        print(f"  [bill_to_exclude] Rows excluded by BillToExclude    : {excluded_count:,}")
        print(f"  [bill_to_exclude] Revenue rows after exclusion      : {final_count:,}")
    else:
        logger.warning("Bill To exclusion: could not read row counts from staging tables.")

    # --- check validation table exists ---
    exists = con.execute(
        "SELECT COUNT(*) FROM information_schema.tables "
        "WHERE table_schema = ? AND table_name = ?",
        [_SM_SCHEMA, _VAL_NAME],
    ).fetchone()[0]
    if not exists:
        return

    # --- top excluded Bill To values by row count ---
    try:
        top_rows = con.execute(
            f"""
            SELECT
              bill_to,
              COUNT(*) AS row_count,
              SUM(ext_inv_val_usd) AS total_inv_val_usd
            FROM {_VAL_TABLE}
            GROUP BY bill_to
            ORDER BY row_count DESC
            LIMIT 5
            """
        ).fetchall()
        if top_rows:
            print("  [bill_to_exclude] Top excluded Bill To values:")
            for bill_to, rc, val in top_rows:
                val_str = f"{val:,.0f}" if val is not None else "N/A"
                print(f"    {str(bill_to):<20s}  {rc:5d} rows  Ext Inv Val(USD): {val_str}")
    except Exception as exc:
        logger.warning("Bill To exclusion: could not query top excluded values: %s", exc)

    # --- write audit CSV ---
    try:
        year, month_num = month.split("-")
        validation_dir = Path("data") / "validation" / year / month_num
        validation_dir.mkdir(parents=True, exist_ok=True)
        csv_path = validation_dir / "excluded_bill_to_revenue.csv"

        rows = con.execute(f"SELECT * FROM {_VAL_TABLE}").fetchall()
        description = con.description
        col_names = [d[0] for d in description]

        with open(csv_path, "w", newline="", encoding="utf-8") as fh:
            writer = _csv.writer(fh)
            writer.writerow(col_names)
            writer.writerows(rows)

        print(f"  [bill_to_exclude] Audit CSV written: {csv_path}")
        logger.info("Bill To exclusion audit CSV: %s (%d rows)", csv_path, len(rows))
    except Exception as exc:
        logger.warning("Bill To exclusion: failed to write audit CSV: %s", exc)


def _report_allocation_diagnostics(
    con: duckdb.DuckDBPyConnection,
    month: str,
) -> None:
    """
    Write sql_allocation_diagnostics.csv to data/validation/YYYY/MM/.

    Captures:
      - stg_item_cost row count
      - map_item_cost row count
      - mart_sqldb rows broken down by item_cost_match_status
      - rows where allocation fields are zero while qty_invoiced / ext_inv_val are non-zero
    """
    import csv as _csv

    _STG_IC  = f"{_SM_SCHEMA}.stg_item_cost"
    _MAP_IC  = f"{_SM_SCHEMA}.map_item_cost"
    _MART    = f"{_SM_SCHEMA}.mart_sqldb"

    year, month_num = month.split("-")
    validation_dir = Path("data") / "validation" / year / month_num
    validation_dir.mkdir(parents=True, exist_ok=True)
    out_path = validation_dir / "sql_allocation_diagnostics.csv"

    rows_out: list[tuple] = []

    def _safe_count(query: str) -> int:
        try:
            return con.execute(query).fetchone()[0]
        except Exception:
            return -1

    # ── row counts ──────────────────────────────────────────────────────────
    stg_ic_count = _safe_count(f"SELECT COUNT(*) FROM {_STG_IC}")
    map_ic_count = _safe_count(f"SELECT COUNT(*) FROM {_MAP_IC}")
    mart_count   = _safe_count(f"SELECT COUNT(*) FROM {_MART}")

    rows_out.append(("metric", "value"))
    rows_out.append(("stg_item_cost_rows",  stg_ic_count))
    rows_out.append(("map_item_cost_rows",  map_ic_count))
    rows_out.append(("mart_sqldb_rows",     mart_count))

    print(f"  [alloc_diag] stg_item_cost rows : {stg_ic_count:,}")
    print(f"  [alloc_diag] map_item_cost rows : {map_ic_count:,}")
    print(f"  [alloc_diag] mart_sqldb rows    : {mart_count:,}")

    # ── item_cost_match_status breakdown ─────────────────────────────────────
    try:
        status_rows = con.execute(
            f"SELECT item_cost_match_status, COUNT(*) AS cnt "
            f"FROM {_MART} GROUP BY item_cost_match_status ORDER BY cnt DESC"
        ).fetchall()
        for status, cnt in status_rows:
            rows_out.append((f"match_status:{status}", cnt))
            print(f"  [alloc_diag] {status}: {cnt:,} rows")
    except Exception as exc:
        logger.warning("alloc_diag: could not query item_cost_match_status: %s", exc)

    # ── zero-allocation rows where revenue is non-zero ──────────────────────
    _ZERO_ALLOC_SQL = f"""
    SELECT COUNT(*) FROM {_MART}
    WHERE (dm_usd   IS NULL OR dm_usd   = 0)
      AND (dl       IS NULL OR dl       = 0)
      AND (burden   IS NULL OR burden   = 0)
      AND (landing  IS NULL OR landing  = 0)
      AND (tor_total IS NULL OR tor_total = 0)
      AND ABS(COALESCE(qty_invoiced, 0)) > 0
      AND ABS(COALESCE(ext_inv_val,  0)) > 0
    """
    zero_alloc = _safe_count(_ZERO_ALLOC_SQL)
    rows_out.append(("zero_alloc_nonzero_revenue_rows", zero_alloc))
    if zero_alloc > 0:
        print(
            f"  [alloc_diag] WARNING: {zero_alloc:,} rows have zero allocation "
            f"(DM$+DL+Burden+Landing+TOR=0) but non-zero qty/revenue"
        )
    else:
        print(f"  [alloc_diag] All revenue rows have non-zero allocation (good)")

    # ── per-field zero counts ────────────────────────────────────────────────
    for field in ("dm_usd", "dl", "burden", "landing", "consol_cost", "tor_total"):
        col = "ext_inv_val - consol_sm_usd" if field == "consol_cost" else field
        zero_q = (
            f"SELECT COUNT(*) FROM {_MART} "
            f"WHERE ({col} IS NULL OR {col} = 0) "
            f"  AND ABS(COALESCE(qty_invoiced, 0)) > 0 "
            f"  AND ABS(COALESCE(ext_inv_val,  0)) > 0"
        )
        zero_cnt = _safe_count(zero_q)
        rows_out.append((f"zero_{field}_nonzero_revenue_rows", zero_cnt))

    # ── write CSV ────────────────────────────────────────────────────────────
    try:
        with open(out_path, "w", newline="", encoding="utf-8") as fh:
            writer = _csv.writer(fh)
            for row in rows_out:
                writer.writerow(row)
        print(f"  [alloc_diag] Diagnostics written: {out_path}")
        logger.info("Allocation diagnostics: %s", out_path)
    except Exception as exc:
        logger.warning("alloc_diag: failed to write CSV: %s", exc)


def _compute_control_totals(con: duckdb.DuckDBPyConnection, result: TransformResult) -> None:
    # mart_sqldb column names (snake_case); curated_revenue uses Excel names
    if "mart_sqldb" in result.table_names:
        result.control_totals["month_revenue"] = _coalesce_sum(
            con, "mart_sqldb", "ext_inv_val"
        )
        result.control_totals["month_consol_sm"] = _coalesce_sum(
            con, "mart_sqldb", "consol_sm_usd"
        )
    if "curated_backlog" in result.table_names:
        result.control_totals["month_backlog_value"] = _coalesce_sum(
            con, "curated_backlog", "order_value"
        )
    if "curated_gl" in result.table_names:
        result.control_totals["month_gl_debits"] = _coalesce_sum(con, "curated_gl", "debit")
        result.control_totals["month_gl_credits"] = _coalesce_sum(con, "curated_gl", "credit")


# ---------------------------------------------------------------------------
# YTD revenue accumulation
# ---------------------------------------------------------------------------

def _build_revenue_ytd_tables(
    con: duckdb.DuckDBPyConnection,
    month: str,
    config: dict,
    result: TransformResult,
) -> None:
    """
    Build curated_revenue_monthly (accumulated) and curated_revenue_ytd (view)
    in the current month's DuckDB by unioning:
      - finalized mart_sqldb.parquet files from prior months in the YTD range
      - current month's reporting_automation.mart_sqldb

    Incremental safety
    ------------------
    Prior months come from immutable finalized Parquets (data/finalized/YYYY/MM/).
    The current month always comes from mart_sqldb rebuilt by SQLMesh — so re-running
    the same month never duplicates rows; it simply replaces the current contribution.

    Enable via config:  cumulative.revenue.enabled = true
    YTD range from:     cumulative.revenue.ytd_start  (YYYY-MM, defaults to Jan of year)
    """
    cumulative_cfg = config.get("cumulative") or {}
    revenue_cfg = cumulative_cfg.get("revenue") or {}
    if not revenue_cfg.get("enabled", False):
        return

    year, month_num_str = month.split("-")
    year_int, month_int = int(year), int(month_num_str)
    current_yyyymm_str = f"{year_int:04d}{month_int:02d}"  # e.g. "202604"

    # YTD start defaults to January of the reporting year
    ytd_start = revenue_cfg.get("ytd_start", f"{year}-01")
    try:
        sy, sm = int(ytd_start[:4]), int(ytd_start[5:7])
    except (ValueError, IndexError):
        sy, sm = year_int, 1
    year_start_str = f"{sy:04d}{sm:02d}"  # e.g. "202601"

    finalized_root = Path(config["paths"]["finalized_root"])

    print(f"  [ytd] Building YTD revenue tables ({year_start_str} → {current_yyyymm_str})...")

    # --- Find finalized mart_sqldb.parquet files for prior months in YTD range ---
    prior_paths: list[str] = []
    missing_months: list[str] = []

    y, m = sy, sm
    while (y * 100 + m) < (year_int * 100 + month_int):
        mart_path = finalized_root / f"{y:04d}" / f"{m:02d}" / "mart_sqldb.parquet"
        if mart_path.is_file():
            prior_paths.append(mart_path.as_posix())
        else:
            missing_months.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m, y = 1, y + 1

    if missing_months:
        result.warnings.append(
            "YTD revenue: finalized mart_sqldb.parquet missing for: "
            + ", ".join(missing_months)
            + ". Run 'Finalize month' for those months to include them in YTD."
        )

    # --- Verify mart_sqldb exists in current DuckDB ---
    mart_exists = con.execute(
        "SELECT COUNT(*) FROM information_schema.tables "
        "WHERE table_schema = ? AND table_name = ?",
        [_SM_SCHEMA, "mart_sqldb"],
    ).fetchone()[0]
    if not mart_exists:
        result.warnings.append("YTD revenue: mart_sqldb not found — skipping YTD build.")
        return

    # --- Build curated_revenue_monthly ---
    # Immutable prior months from finalized Parquets + current month from mart_sqldb.
    # Drop/recreate each run — idempotent because prior months come from immutable files.
    con.execute("DROP TABLE IF EXISTS curated_revenue_monthly")

    current_select = f"SELECT * FROM {_SM_SCHEMA}.mart_sqldb"
    if prior_paths:
        parquet_list = "[" + ", ".join(f"'{p}'" for p in prior_paths) + "]"
        con.execute(
            f"""
            CREATE TABLE curated_revenue_monthly AS
            SELECT * FROM read_parquet({parquet_list})
            UNION ALL
            {current_select}
            """
        )
    else:
        con.execute(f"CREATE TABLE curated_revenue_monthly AS {current_select}")

    _register_table(result, con, "curated_revenue_monthly")

    # --- curated_revenue_ytd: year-range filter on the monthly table ---
    # inv_yyyymm is VARCHAR (e.g. '202604') — string comparison is safe for YYYYMM format.
    con.execute(
        f"""
        CREATE OR REPLACE VIEW curated_revenue_ytd AS
        SELECT * FROM curated_revenue_monthly
        WHERE inv_yyyymm >= '{year_start_str}'
          AND inv_yyyymm <= '{current_yyyymm_str}'
        """
    )
    _register_view(result, "curated_revenue_ytd")

    # --- YTD summary views (use mart_sqldb snake_case column names) ---
    con.execute(
        """
        CREATE OR REPLACE VIEW ytd_revenue_by_customer AS
        SELECT
          end_cust,
          oem_re,
          billto_cust_name_re,
          channel,
          SUM(ext_inv_val)            AS total_ext_inv_val_ytd,
          SUM(consol_sm_usd)          AS total_consol_sm_ytd,
          SUM(qty_invoiced)           AS total_qty_invoiced_ytd,
          COUNT(*)                    AS row_count_ytd,
          COUNT(DISTINCT inv_yyyymm)  AS months_active
        FROM curated_revenue_ytd
        GROUP BY end_cust, oem_re, billto_cust_name_re, channel
        ORDER BY total_ext_inv_val_ytd DESC
        """
    )
    con.execute(
        """
        CREATE OR REPLACE VIEW ytd_revenue_by_product AS
        SELECT
          item_group,
          prod_series_re,
          SUM(ext_inv_val)            AS total_ext_inv_val_ytd,
          SUM(consol_sm_usd)          AS total_consol_sm_ytd,
          SUM(qty_invoiced)           AS total_qty_invoiced_ytd,
          COUNT(*)                    AS row_count_ytd,
          COUNT(DISTINCT inv_yyyymm)  AS months_with_sales
        FROM curated_revenue_ytd
        GROUP BY item_group, prod_series_re
        ORDER BY total_ext_inv_val_ytd DESC
        """
    )
    con.execute(
        """
        CREATE OR REPLACE VIEW ytd_revenue_by_month AS
        SELECT
          inv_yyyymm,
          SUM(ext_inv_val)   AS monthly_ext_inv_val,
          SUM(consol_sm_usd) AS monthly_consol_sm,
          SUM(qty_invoiced)  AS monthly_qty_invoiced,
          COUNT(*)           AS row_count,
          SUM(SUM(ext_inv_val)) OVER (ORDER BY inv_yyyymm) AS cumulative_ext_inv_val
        FROM curated_revenue_ytd
        GROUP BY inv_yyyymm
        ORDER BY inv_yyyymm
        """
    )
    _register_view(result, "ytd_revenue_by_customer")
    _register_view(result, "ytd_revenue_by_product")
    _register_view(result, "ytd_revenue_by_month")

    # --- Validate and set control totals ---
    _validate_revenue_ytd(con, current_yyyymm_str, year_start_str, result)

    ytd_total = float(
        con.execute(
            "SELECT COALESCE(SUM(ext_inv_val), 0) FROM curated_revenue_ytd"
        ).fetchone()[0] or 0
    )
    month_total = float(
        con.execute(
            f"SELECT COALESCE(SUM(ext_inv_val), 0) FROM {_SM_SCHEMA}.mart_sqldb"
        ).fetchone()[0] or 0
    )
    result.control_totals["ytd_revenue"]   = ytd_total
    result.control_totals["month_revenue"] = month_total

    monthly_rows = result.row_counts.get("curated_revenue_monthly", 0)
    ytd_rows = con.execute("SELECT COUNT(*) FROM curated_revenue_ytd").fetchone()[0]
    print(
        f"  [ytd] curated_revenue_monthly: {monthly_rows:,} rows  "
        f"curated_revenue_ytd: {ytd_rows:,} rows"
    )
    print(
        f"  [ytd] Month ext_inv_val: {month_total:,.2f}  "
        f"YTD ext_inv_val: {ytd_total:,.2f}"
    )


def _validate_revenue_ytd(
    con: duckdb.DuckDBPyConnection,
    current_yyyymm_str: str,
    year_start_str: str,
    result: TransformResult,
) -> None:
    """Incremental-safety and YTD-consistency checks for curated_revenue_monthly."""

    def _safe_count(query: str) -> int:
        try:
            return con.execute(query).fetchone()[0]
        except Exception:
            return -1

    # NULL inv_yyyymm
    null_count = _safe_count(
        "SELECT COUNT(*) FROM curated_revenue_monthly WHERE inv_yyyymm IS NULL"
    )
    if null_count > 0:
        result.warnings.append(
            f"YTD validate: {null_count} rows have NULL inv_yyyymm in curated_revenue_monthly."
        )

    # No future months in YTD view
    future = _safe_count(
        f"SELECT COUNT(*) FROM curated_revenue_ytd WHERE inv_yyyymm > '{current_yyyymm_str}'"
    )
    if future > 0:
        result.warnings.append(
            f"YTD validate: {future} rows have future inv_yyyymm in curated_revenue_ytd."
        )

    # No months before YTD start in YTD view
    pre_ytd = _safe_count(
        f"SELECT COUNT(*) FROM curated_revenue_ytd WHERE inv_yyyymm < '{year_start_str}'"
    )
    if pre_ytd > 0:
        result.warnings.append(
            f"YTD validate: {pre_ytd} rows before YTD start ({year_start_str}) "
            f"in curated_revenue_ytd."
        )

    # Current-month total in YTD view must match mart_sqldb total
    try:
        ytd_current = float(
            con.execute(
                f"SELECT COALESCE(SUM(ext_inv_val), 0) FROM curated_revenue_ytd "
                f"WHERE inv_yyyymm = '{current_yyyymm_str}'"
            ).fetchone()[0] or 0
        )
        mart_current = float(
            con.execute(
                f"SELECT COALESCE(SUM(ext_inv_val), 0) FROM {_SM_SCHEMA}.mart_sqldb "
                f"WHERE inv_yyyymm = '{current_yyyymm_str}'"
            ).fetchone()[0] or 0
        )
        if abs(ytd_current - mart_current) > 0.01:
            result.warnings.append(
                f"YTD validate: current-month ({current_yyyymm_str}) ext_inv_val mismatch — "
                f"YTD view: {ytd_current:,.2f}  mart_sqldb: {mart_current:,.2f}"
            )
        else:
            print(
                f"  [ytd_validate] Current month ({current_yyyymm_str}) ext_inv_val "
                f"matches mart_sqldb: {mart_current:,.2f}"
            )
    except Exception as exc:
        result.warnings.append(f"YTD validate: could not compare current-month totals: {exc}")

    # Row counts by inv_yyyymm
    try:
        month_counts = con.execute(
            "SELECT inv_yyyymm, COUNT(*) FROM curated_revenue_monthly "
            "GROUP BY inv_yyyymm ORDER BY inv_yyyymm"
        ).fetchall()
        if month_counts:
            print("  [ytd_validate] Row counts by inv_yyyymm:")
            for ym, cnt in month_counts:
                marker = " ← current" if str(ym) == current_yyyymm_str else ""
                print(f"    {ym}: {cnt:,} rows{marker}")
    except Exception as exc:
        result.warnings.append(f"YTD validate: could not read month row counts: {exc}")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def run_sqlmesh_transform(month: str, config: dict) -> TransformResult:
    """
    Execute the full SQLMesh transformation pipeline for *month*.

    Steps
    -----
    1. Prepare raw Excel files → normalised Parquet  (Polars)
    2. Run SQLMesh plan → apply                       (SQLMesh + DuckDB)
    3. Connect to the resulting DuckDB file           (duckdb)
    4. Create compatibility views for export.py       (duckdb)
    5. Build cumulative (YTD) tables                  (shared logic)
    6. Compute control totals                         (shared logic)
    7. Return TransformResult

    Parameters
    ----------
    month  : YYYY-MM reporting month string
    config : pipeline config dict from load_settings()
    """
    if not _sqlmesh_available():
        raise ImportError(
            "SQLMesh is not installed. Run: pip install sqlmesh\n"
            "Or: pip install -r requirements.txt"
        )

    sm_project_path = Path(__file__).resolve().parent / "sqlmesh_project"
    if not sm_project_path.exists():
        raise FileNotFoundError(
            f"SQLMesh project directory not found: {sm_project_path}\n"
            "Expected: src/sqlmesh_project/"
        )

    year, month_num = month.split("-")

    # ------------------------------------------------------------------
    # Step 1 — Prepare: Excel → Parquet (Polars)
    # ------------------------------------------------------------------
    print("  [prepare] Converting source files to Parquet...")
    try:
        prep_result = prepare_data(month, config)
        prepared_dir = Path(prep_result.prepared_dir)
        if prep_result.warnings:
            for w in prep_result.warnings:
                print(f"  [prepare] WARN: {w}")
    except FileNotFoundError as exc:
        raise RuntimeError(f"Data preparation failed: {exc}") from exc

    # ------------------------------------------------------------------
    # Step 2 — SQLMesh plan → apply
    # ------------------------------------------------------------------
    transform_dir = Path("data") / "transform" / year / month_num
    transform_dir.mkdir(parents=True, exist_ok=True)
    db_path = str((transform_dir / "sqlmesh.db").resolve())

    variables = _build_sm_variables(month, config, prepared_dir)

    print("  [sqlmesh] Running SQLMesh plan → apply...")
    _run_sqlmesh_plan(
        sm_project_path=sm_project_path,
        db_path=db_path,
        variables=variables,
        skip_tests=False,
    )

    # ------------------------------------------------------------------
    # Step 3 — Connect to the resulting DuckDB file
    # ------------------------------------------------------------------
    print("  [sqlmesh] Connecting to transform database...")
    con = duckdb.connect(db_path, read_only=False)
    result = TransformResult(con=con)

    # ------------------------------------------------------------------
    # Step 4 — Compatibility views
    # ------------------------------------------------------------------
    _build_compatibility_views(con, result)
    _build_summary_views(con, result)
    _inspect_validation_tables(con, result)
    _report_bill_to_exclusions(con, result, month)
    _report_allocation_diagnostics(con, month)

    # if not result.table_names:
    #     raise RuntimeError(
    #         "No curated tables were found in the SQLMesh output database.\n"
    #         f"Database: {db_path}\n"
    #         "Check SQLMesh model SQL for errors and ensure variables are set correctly."
    #     )

    # ------------------------------------------------------------------
    # Step 5 — Collect unmapped warnings
    # ------------------------------------------------------------------
    #_collect_unmapped_warnings(con, result)

    # ------------------------------------------------------------------
    # Step 6 — Build YTD revenue tables
    # ------------------------------------------------------------------
    _build_revenue_ytd_tables(con, month, config, result)

    # ------------------------------------------------------------------
    # Step 8 — Customer CON Excel report (optional, enabled by default)
    # ------------------------------------------------------------------
    _generate_customer_con_report(con, month, config, result)

    # ------------------------------------------------------------------
    # Step 9 — Curated Revenue Excel export (optional, enabled by default)
    # ------------------------------------------------------------------
    _generate_curated_revenue_report(con, month, config, result)

    return result


def _generate_customer_con_report(
    con: duckdb.DuckDBPyConnection,
    month: str,
    config: dict,
    result: TransformResult,
) -> None:
    """
    Generate the Customer CON Excel report if enabled in config.

    Config flag (config dict key, default True):
      config["reports"]["customer_con"]["enabled"]

    Failures are logged as warnings and added to result.warnings so the
    pipeline continues — a report generation failure must not block export.
    """
    reports_cfg = config.get("reports", {}) or {}
    con_cfg     = reports_cfg.get("customer_con", {}) or {}
    enabled     = con_cfg.get("enabled", True)
    if not enabled:
        logger.info("Customer CON report generation is disabled in config.")
        return

    # Check that mart_customer_con_wide exists before attempting to generate
    wide_table = f"{_SM_SCHEMA}.mart_customer_con_wide"
    table_exists = con.execute(
        "SELECT COUNT(*) FROM information_schema.tables "
        "WHERE table_schema = ? AND table_name = ?",
        [_SM_SCHEMA, "mart_customer_con_wide"],
    ).fetchone()[0]

    if not table_exists:
        msg = (
            "mart_customer_con_wide not found in DuckDB — "
            "Customer CON report skipped. "
            "Check that the CON mart models were included in the SQLMesh plan."
        )
        logger.warning(msg)
        result.warnings.append(msg)
        return

    try:
        if __package__ in {None, ""}:
            from src.reports.generate_customer_con import generate_customer_con
        else:
            from .reports.generate_customer_con import generate_customer_con

        print("  [customer_con] Generating Customer CON Excel report...")
        wb_path = generate_customer_con(month, config, con)
        print(f"  [customer_con] Report saved: {wb_path}")
        logger.info("Customer CON report: %s", wb_path)
        result.warnings  # preserve existing
    except RuntimeError as exc:
        # Pre-write validation failure: log clearly, add to warnings, don't crash pipeline
        msg = f"Customer CON report VALIDATION FAILED: {exc}"
        logger.error(msg)
        result.warnings.append(msg)
        print(f"  [customer_con] ERROR: {exc}")
    except Exception as exc:
        msg = f"Customer CON report generation error: {type(exc).__name__}: {exc}"
        logger.warning(msg)
        result.warnings.append(msg)
        print(f"  [customer_con] WARNING: {msg}")


def _generate_curated_revenue_report(
    con: duckdb.DuckDBPyConnection,
    month: str,
    config: dict,
    result: TransformResult,
) -> None:
    """
    Export curated_revenue to Excel if enabled in config.

    Config flag (default True):
      config["reports"]["curated_revenue"]["enabled"]
    """
    reports_cfg = config.get("reports", {}) or {}
    cr_cfg      = reports_cfg.get("curated_revenue", {}) or {}
    enabled     = cr_cfg.get("enabled", True)
    if not enabled:
        logger.info("Curated Revenue report export is disabled in config.")
        return

    try:
        if __package__ in {None, ""}:
            from src.reports.generate_curated_revenue import generate_curated_revenue
        else:
            from .reports.generate_curated_revenue import generate_curated_revenue

        print("  [curated_revenue] Generating Curated Revenue Excel export...")
        wb_path = generate_curated_revenue(month, config, con)
        print(f"  [curated_revenue] Saved: {wb_path}")
        logger.info("Curated Revenue export: %s", wb_path)
    except Exception as exc:
        msg = f"Curated Revenue export error: {type(exc).__name__}: {exc}"
        logger.warning(msg)
        result.warnings.append(msg)
        print(f"  [curated_revenue] WARNING: {msg}")


# ---------------------------------------------------------------------------
# Standalone test / debug entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")
    _config = load_settings()
    _month = str(_config.get("month", "2025-01"))
    print(f"Running SQLMesh transform for {_month}...")
    _result = run_sqlmesh_transform(_month, _config)
    print(f"Done. Tables: {_result.table_names}")
    print(f"Row counts: {_result.row_counts}")

