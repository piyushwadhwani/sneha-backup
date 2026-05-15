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
                for col in ("missing_map_pc", "validation_key", "id")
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


def _compute_control_totals(con: duckdb.DuckDBPyConnection, result: TransformResult) -> None:
    if "curated_revenue" in result.table_names:
        result.control_totals["month_revenue"] = _coalesce_sum(
            con, "curated_revenue", "revenue_amount"
        )
        result.control_totals["month_revenue_reporting"] = _coalesce_sum(
            con, "curated_revenue", "revenue_reporting_currency"
        )
    if "curated_backlog" in result.table_names:
        result.control_totals["month_backlog_value"] = _coalesce_sum(
            con, "curated_backlog", "order_value"
        )
    if "curated_gl" in result.table_names:
        result.control_totals["month_gl_debits"] = _coalesce_sum(con, "curated_gl", "debit")
        result.control_totals["month_gl_credits"] = _coalesce_sum(con, "curated_gl", "credit")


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
    # Step 6 — Build cumulative (YTD) tables
    # ------------------------------------------------------------------
    # print("  [cumulative] Building YTD tables...")
    # build_cumulative_tables(con, month, config, result)

    # # ------------------------------------------------------------------
    # # Step 7 — Control totals
    # # ------------------------------------------------------------------
    # _compute_control_totals(con, result)

    # # Summary
    # print(f"\n  Transform summary:")
    # print(f"    Tables  : {len(result.table_names)}")
    # print(f"    Views   : {len(result.view_names)}")
    # print(f"    Warnings: {len(result.warnings)}")
    # for name in result.table_names:
    #     print(f"      {name}: {result.row_counts.get(name, 0)} rows")

    return result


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

