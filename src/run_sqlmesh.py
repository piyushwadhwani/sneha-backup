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
6. Build cumulative (YTD) tables using the shared logic in transform_utils.py.

Compatibility
-------------
The returned TransformResult is identical in structure to what transform.py
previously returned, so export.py and report.py need no changes.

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

# SQLMesh 0.234.x still calls isinstance(node, ast.Str) when stripping docstrings
# (sqlmesh.utils.metaprogramming.normalize_source). ast.Str was deprecated in
# 3.8 and removed in 3.12 — on Python 3.12+ this raises AttributeError before
# any model can load. Shim ast.Str back as a virtual class whose isinstance
# check matches the modern ast.Constant(value=str) form. Drop this once SQLMesh
# upstream stops referencing ast.Str.
import ast as _ast
if not hasattr(_ast, "Str"):
    class _AstStrMeta(type):
        def __instancecheck__(cls, instance):
            return isinstance(instance, _ast.Constant) and isinstance(instance.value, str)
    class _AstStrCompat(metaclass=_AstStrMeta):
        pass
    _ast.Str = _AstStrCompat  # type: ignore[attr-defined]

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from src.config_loader import load_settings
    from src.transform_utils import (
        TransformResult,
        _coalesce_sum,
        _collect_unmapped_warnings,
        _register_table,
        _register_view,
        _safe_identifier,
    )
    from src.prepare_data import prepare as prepare_data
else:
    from .config_loader import load_settings
    from .transform_utils import (
        TransformResult,
        _coalesce_sum,
        _collect_unmapped_warnings,
        _register_table,
        _register_view,
        _safe_identifier,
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
# curated_revenue is the stable export surface; it now selects from mart_sqldb
# (the mis-ship-adjusted view). mart_sqldb_original is the raw per-month snapshot
# and is finalized to data/finalized/YYYY/MM/mart_sqldb_original.parquet so that
# ledger edits applied later can flow through prior months without re-finalization.
# YTD tables are now built as SQLMesh models (curated_revenue_monthly / _ytd).
_CURATED_TABLES = [
    "curated_revenue",
    "mart_sqldb",
    "mart_sqldb_original",
    "curated_revenue_monthly",
    "curated_revenue_ytd",
]

_SUMMARY_VIEWS_YTD = [
    "ytd_revenue_by_customer",
    "ytd_revenue_by_product",
    "ytd_revenue_by_month",
]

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


def _build_misship_original_month_lookup(config: dict):
    """Return a callable (invoice, domain) -> [YYYY-MM, ...] that looks up
    the months in which an invoice appears in mart_sqldb_original across all
    available curated + finalized parquets.

    Used by build_master_ledger() to resolve ORIGINAL_MONTH for rows where
    the upload xlsx left it blank.  Returns None if no parquets are available
    (e.g. fresh repo) — in which case blanks stay blank and are reported as
    unresolved.
    """
    paths_cfg = config.get("paths", {}) or {}
    data_root = Path(paths_cfg.get("data_root", "data"))

    candidates: list[Path] = []
    finalized_root = Path(paths_cfg.get("finalized_root", data_root / "finalized"))
    if finalized_root.is_dir():
        for p in finalized_root.glob("*/*/mart_sqldb_original.parquet"):
            candidates.append(p)
        for legacy in finalized_root.glob("*/*/mart_sqldb.parquet"):
            sibling = legacy.parent / "mart_sqldb_original.parquet"
            if not sibling.is_file():
                candidates.append(legacy)
    curated_root = Path(paths_cfg.get("curated_root", data_root / "curated"))
    if curated_root.is_dir():
        for p in curated_root.glob("*/*/v*/mart_sqldb_original.parquet"):
            candidates.append(p)
        for legacy in curated_root.glob("*/*/v*/mart_sqldb.parquet"):
            sibling = legacy.parent / "mart_sqldb_original.parquet"
            if not sibling.is_file():
                candidates.append(legacy)

    if not candidates:
        return None

    posix = [str(p.resolve()).replace("\\", "/") for p in candidates]
    paths_sql = "[" + ", ".join(f"'{p}'" for p in posix) + "]"

    def lookup(invoice: str, domain: str) -> list[str]:
        if not invoice:
            return []
        con = duckdb.connect()
        try:
            sql = f"""
              SELECT DISTINCT CAST(inv_yyyymm AS VARCHAR) AS ym
              FROM read_parquet({paths_sql}, union_by_name=true)
              WHERE UPPER(TRIM(CAST(invoice_number AS VARCHAR))) = ?
                {"AND UPPER(TRIM(CAST(domain AS VARCHAR))) = ?" if domain else ""}
            """
            params = [invoice.strip().upper()]
            if domain:
                params.append(domain.strip().upper())
            rows = con.execute(sql, params).fetchall()
        finally:
            con.close()
        # build_master_ledger normalises YYYYMM → YYYY-MM via _safe_lookup,
        # so we can return whatever duckdb gave us.
        return [str(r[0]) for r in rows if r[0] is not None]

    return lookup


def _build_sm_variables(month: str, config: dict, prepared_dir: Path) -> dict[str, Any]:
    """Build the SQLMesh variable dict from the pipeline config."""
    transform_cfg = config.get("transform", {})

    # YTD accumulation variables used by @ytd_prior_months_union / @ytd_start_yyyymm
    paths_cfg = config.get("paths", {})
    finalized_root = str(Path(paths_cfg.get("finalized_root", "data/finalized")).resolve())
    ytd_start_month = paths_cfg.get("ytd_start_month", f"{month[:4]}-01")
    try:
        sy, sm = int(ytd_start_month[:4]), int(ytd_start_month[5:7])
        ytd_start_yyyymm = sy * 100 + sm
    except (ValueError, IndexError):
        ytd_start_yyyymm = int(month[:4]) * 100 + 1

    # Mis-ship ledger path — defaults to data/curated/misship_ledger.parquet
    # (built by misship_service.build_master_ledger from monthly raw uploads).
    # Configurable so tests can point at an isolated fixture.
    misship_cfg = config.get("misship", {}) or {}
    misship_ledger_path = misship_cfg.get(
        "ledger_path",
        str((Path("data") / "curated" / "misship_ledger.parquet").resolve()),
    )

    return {
        "report_month":         month,
        "fx_rate":              float(transform_cfg.get("fx_rate", 1.35)),
        "EXCEL_DATA_SHEET":     str(transform_cfg.get("excel_data_sheet", "Sheet1")),
        # Absolute base dir used by the @prepared_path macro in staging models
        "PREPARED_DATA_DIR":    str(prepared_dir.resolve()),
        # YTD accumulation: absolute path to finalized/ and YYYYMM integer start
        "FINALIZED_ROOT":       finalized_root,
        "YTD_START_YYYYMM":     ytd_start_yyyymm,
        # Mis-ship ledger parquet path (used by @misship_ledger_select macro)
        "MISSHIP_LEDGER_PATH":  str(Path(misship_ledger_path).resolve()),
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
    from sqlmesh.core.console import (
        create_console,
        get_console,
        set_console,
    )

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

    # When SQLMesh is instantiated programmatically (no CLI bootstrap), the
    # global console defaults to NoopConsole — which silently swallows the
    # "Failed models" detail that follows a BinderException, leaving only the
    # generic "Plan application failed." message. Install a real terminal
    # console so the underlying model error reaches stdout.
    prev_console = get_console()
    set_console(create_console())

    ctx = Context(paths=[str(sm_project_path)], config=sm_config)
    try:
        logger.info("Running SQLMesh plan -> apply (environment: prod)")
        ctx.plan(
            environment="prod",
            auto_apply=True,
            no_prompts=True,
            skip_tests=skip_tests,
        )
        logger.info("SQLMesh plan completed successfully")
    finally:
        ctx.close()
        set_console(prev_console)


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
    Expose monthly and YTD summary mart views as plain-name views for export.py.
    SQLMesh materialises these as reporting_automation.<name>.
    """
    all_views = list(_SUMMARY_VIEWS) + list(_SUMMARY_VIEWS_YTD)
    for view in all_views:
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
# YTD revenue — now handled by SQLMesh models, not Python
# ---------------------------------------------------------------------------
# curated_revenue_monthly (FULL model) and curated_revenue_ytd (VIEW model)
# are built by SQLMesh via the @ytd_prior_months_union() and @ytd_start_yyyymm()
# macros in macros/__init__.py.  FINALIZED_ROOT and YTD_START_YYYYMM are passed
# as SQLMesh variables from _build_sm_variables().  No Python accumulation needed.

def _log_ytd_summary(con: duckdb.DuckDBPyConnection, month: str, result: TransformResult) -> None:
    """Log YTD row counts and set control totals after SQLMesh has built the tables."""
    year, month_num_str = month.split("-")
    current_yyyymm = int(year) * 100 + int(month_num_str)

    def _safe_query(sql: str, default=0):
        try:
            return con.execute(sql).fetchone()[0] or default
        except Exception:
            return default

    monthly_rows = _safe_query(f"SELECT COUNT(*) FROM {_SM_SCHEMA}.curated_revenue_monthly")
    ytd_rows     = _safe_query(f"SELECT COUNT(*) FROM {_SM_SCHEMA}.curated_revenue_ytd")
    ytd_total    = float(_safe_query(
        f"SELECT COALESCE(SUM(ext_inv_val), 0) FROM {_SM_SCHEMA}.curated_revenue_ytd"
    ))
    month_total  = float(_safe_query(
        f"SELECT COALESCE(SUM(ext_inv_val), 0) FROM {_SM_SCHEMA}.mart_sqldb"
    ))

    # Warn if any NULL inv_yyyymm leaked through (staging filter should prevent this)
    null_count = _safe_query(
        f"SELECT COUNT(*) FROM {_SM_SCHEMA}.curated_revenue_monthly WHERE inv_yyyymm IS NULL"
    )
    if null_count > 0:
        result.warnings.append(
            f"YTD: {null_count} rows have NULL inv_yyyymm in curated_revenue_monthly."
        )

    result.control_totals["ytd_revenue"]   = ytd_total
    result.control_totals["month_revenue"] = month_total

    print(
        f"  [ytd] curated_revenue_monthly: {monthly_rows:,} rows  "
        f"curated_revenue_ytd: {ytd_rows:,} rows"
    )
    print(
        f"  [ytd] Month ext_inv_val: {month_total:,.2f}  "
        f"YTD ext_inv_val: {ytd_total:,.2f}"
    )

    try:
        month_counts = con.execute(
            f"SELECT inv_yyyymm, COUNT(*) FROM {_SM_SCHEMA}.curated_revenue_monthly "
            f"GROUP BY inv_yyyymm ORDER BY inv_yyyymm"
        ).fetchall()
        if month_counts:
            print("  [ytd] Row counts by inv_yyyymm:")
            for ym, cnt in month_counts:
                marker = " ← current" if ym == current_yyyymm else ""
                print(f"    {ym}: {cnt:,} rows{marker}")
    except Exception as exc:
        result.warnings.append(f"YTD: could not read month row counts: {exc}")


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
       Includes: mart_sqldb, curated_revenue, curated_revenue_monthly,
                 curated_revenue_ytd, ytd_revenue_by_* summary views
    3. Connect to the resulting DuckDB file           (duckdb)
    4. Create compatibility views for export.py       (duckdb)
    5. Log YTD summary / set control totals           (lightweight)
    6. Return TransformResult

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
    # Step 1b — Build the cross-month misship master ledger parquet
    # ------------------------------------------------------------------
    # The sqlmesh @misship_ledger_select macro reads this parquet. It must be
    # rebuilt every run because a new monthly raw can appear in any month
    # folder, not only the reporting month being processed.
    print("  [misship] Rebuilding misship master ledger from raw uploads...")
    try:
        from src.ui.services.misship_service import build_master_ledger
        paths_cfg = config.get("paths", {}) or {}
        misship_cfg = config.get("misship", {}) or {}
        raw_root = Path(paths_cfg.get("raw_root", "data/raw"))
        master_path = Path(misship_cfg.get(
            "ledger_path",
            str(Path("data") / "curated" / "misship_ledger.parquet"),
        ))
        lookup = _build_misship_original_month_lookup(config)
        ms_result = build_master_ledger(
            raw_root,
            master_path,
            lookup_original_month=lookup,
        )
        print(
            f"  [misship] {ms_result.row_count} row(s) from "
            f"{len(ms_result.source_files)} monthly file(s); "
            f"{ms_result.duplicates_overridden} latest-wins override(s); "
            f"{ms_result.resolved_original_count} original-month resolved; "
            f"{len(ms_result.unresolved_original)} unresolved, "
            f"{len(ms_result.ambiguous_original)} ambiguous."
        )
        for err in ms_result.errors[:5]:
            print(f"  [misship] WARN: {err}")
        if len(ms_result.errors) > 5:
            print(f"  [misship] ... and {len(ms_result.errors) - 5} more issue(s)")
    except Exception as exc:
        # Never block the pipeline on misship build — the macro tolerates a
        # missing parquet (returns an empty SELECT).
        print(f"  [misship] ERROR rebuilding ledger (continuing): {exc}")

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
    # Step 6 — Log YTD summary (tables built by SQLMesh models)
    # ------------------------------------------------------------------
    _log_ytd_summary(con, month, result)

    # ------------------------------------------------------------------
    # Step 8 — Customer CON Excel report (optional, enabled by default)
    # ------------------------------------------------------------------
    _generate_customer_con_report(month, config, result)

    # ------------------------------------------------------------------
    # Step 9 — Curated Revenue Excel export (optional, enabled by default)
    # ------------------------------------------------------------------
    _generate_curated_revenue_report(month, config, result)

    # ------------------------------------------------------------------
    # Step 10 — Combined Customer CON + Curated Revenue workbook
    # ------------------------------------------------------------------
    _generate_customer_con_revenue_report(month, config, result)

    return result


def _generate_customer_con_report(
    month: str,
    config: dict,
    result: TransformResult,
) -> None:
    """
    Generate the Customer CON Excel report if enabled in config.

    Reads from data/reporting/reporting.db (built by run_finalize).
    Skipped with a warning when reporting.db does not exist yet.

    Config flag (default True): config["reports"]["customer_con"]["enabled"]
    """
    reports_cfg = config.get("reports", {}) or {}
    con_cfg     = reports_cfg.get("customer_con", {}) or {}
    enabled     = con_cfg.get("enabled", True)
    if not enabled:
        logger.info("Customer CON report generation is disabled in config.")
        return

    reporting_db_path = config.get("paths", {}).get("reporting_db", "data/reporting/reporting.db")
    if not Path(reporting_db_path).exists():
        msg = (
            "reporting.db not found — Customer CON report skipped. "
            "Finalize the current month first to build reporting.db."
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
        wb_path = generate_customer_con(month, config, reporting_db_path)
        print(f"  [customer_con] Report saved: {wb_path}")
        logger.info("Customer CON report: %s", wb_path)
        result.warnings  # preserve existing
    except RuntimeError as exc:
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
    month: str,
    config: dict,
    result: TransformResult,
) -> None:
    """
    Export curated_revenue to Excel if enabled in config.

    Reads from data/reporting/reporting.db (built by run_finalize).
    Skipped with a warning when reporting.db does not exist yet.

    Config flag (default True): config["reports"]["curated_revenue"]["enabled"]
    """
    reports_cfg = config.get("reports", {}) or {}
    cr_cfg      = reports_cfg.get("curated_revenue", {}) or {}
    enabled     = cr_cfg.get("enabled", True)
    if not enabled:
        logger.info("Curated Revenue report export is disabled in config.")
        return

    reporting_db_path = config.get("paths", {}).get("reporting_db", "data/reporting/reporting.db")
    if not Path(reporting_db_path).exists():
        msg = (
            "reporting.db not found — Curated Revenue report skipped. "
            "Finalize the current month first to build reporting.db."
        )
        logger.warning(msg)
        result.warnings.append(msg)
        return

    try:
        if __package__ in {None, ""}:
            from src.reports.generate_curated_revenue import generate_curated_revenue
        else:
            from .reports.generate_curated_revenue import generate_curated_revenue

        print("  [curated_revenue] Generating Curated Revenue Excel export...")
        wb_path = generate_curated_revenue(month, config, reporting_db_path)
        print(f"  [curated_revenue] Saved: {wb_path}")
        logger.info("Curated Revenue export: %s", wb_path)
    except Exception as exc:
        msg = f"Curated Revenue export error: {type(exc).__name__}: {exc}"
        logger.warning(msg)
        result.warnings.append(msg)
        print(f"  [curated_revenue] WARNING: {msg}")


def _generate_customer_con_revenue_report(
    month: str,
    config: dict,
    result: TransformResult,
) -> None:
    """
    Generate the combined Customer CON + Curated Revenue workbook if enabled.

    Reads from data/reporting/reporting.db (built by run_finalize).
    Skipped with a warning when reporting.db does not exist yet.

    Config flag (default True):
        config["reports"]["customer_con_revenue"]["enabled"]
    """
    reports_cfg = config.get("reports", {}) or {}
    cmb_cfg     = reports_cfg.get("customer_con_revenue", {}) or {}
    enabled     = cmb_cfg.get("enabled", True)
    if not enabled:
        logger.info("Combined Customer CON + Revenue report is disabled in config.")
        return

    reporting_db_path = config.get("paths", {}).get("reporting_db", "data/reporting/reporting.db")
    if not Path(reporting_db_path).exists():
        msg = (
            "reporting.db not found — combined Customer CON + Revenue report skipped. "
            "Finalize the current month first to build reporting.db."
        )
        logger.warning(msg)
        result.warnings.append(msg)
        return

    try:
        if __package__ in {None, ""}:
            from src.reports.generate_customer_con_revenue import generate_customer_con_revenue
        else:
            from .reports.generate_customer_con_revenue import generate_customer_con_revenue

        print("  [combined] Generating combined Customer CON + Curated Revenue workbook...")
        wb_path = generate_customer_con_revenue(month, config, reporting_db_path)
        print(f"  [combined] Saved: {wb_path}")
        logger.info("Combined CON + Revenue report: %s", wb_path)
    except RuntimeError as exc:
        msg = f"Combined CON + Revenue report VALIDATION FAILED: {exc}"
        logger.error(msg)
        result.warnings.append(msg)
        print(f"  [combined] ERROR: {exc}")
    except Exception as exc:
        msg = f"Combined CON + Revenue report error: {type(exc).__name__}: {exc}"
        logger.warning(msg)
        result.warnings.append(msg)
        print(f"  [combined] WARNING: {msg}")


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

