"""
Warehouse module — the single DuckDB store for the post-transformation pipeline.

Background
----------
The database-transformation initiative (started 2026-05-17) replaces the prior
per-month folder layout (raw staging / prepared / curated / curated-vN /
finalized / mappings/snapshots) with one DuckDB database partitioned by `report_period`
(VARCHAR 'YYYY-MM').  See [[database-transformation]] for the full spec.

Phase 1 scope (this file)
-------------------------
* `WAREHOUSE_PATH` constant derived from `PipelineConfig.warehouse_path`.
* `connect()` — context manager yielding a duckdb connection.
* `init_schema(conn)` — idempotent `CREATE TABLE IF NOT EXISTS` for every
  table named in the spec.  Subsequent phases (Phase 2 load, Phase 3 misship,
  Phase 4 UI) will populate them.
* `period_status(conn, period)` / `assert_writable(conn, period)` — helpers
  used by the load pipeline to enforce the FINAL-period write guard.
* CLI entry point: `python -m src.warehouse init` initialises the schema.

Design notes
------------
* `fact_revenue` columns mirror the legacy SQL DB 2026 mart
  (the 63 SQL-DB-2026 business columns + the audit columns appended by load).
* `fact_revenue_adjusted` is identical to `fact_revenue` plus the misship
  bookkeeping columns: `original_inv_yyyymm`, `misship_flag`, `misship_source_period`.
* `fact_backlog` and `fact_gl` columns are derived from the raw input schema
  (`DEFAULT_SCHEMA` in `src.config`) — no mart exists yet.  We snake_case the
  Excel headers so callers can write SQL without quoting.
* `fact_misship_ledger` mirrors the existing `data/curated/misship_ledger.parquet`
  schema, with `report_period` added as the canonical partition key (it equals
  the ledger row's `source_month_yyyymm`).
* `dim_*` tables follow the column layout of the corresponding Excel files in
  `mappings/current/`, with SCD bookkeeping appended:
  `valid_from_period VARCHAR`, `valid_to_period VARCHAR NULL`, `source_sha256 VARCHAR`.
* `control_period.status` is CHECK-constrained to ('EMPTY','DRAFT','FINAL').
* `audit_run.run_type` is CHECK-constrained to ('load','adjusted_rebuild',
  'finalize','unfinalize').

Lazy config import
------------------
This module deliberately avoids importing legacy pipeline modules that were
intentionally left broken at the end of Phase 1.  `WAREHOUSE_PATH` is resolved by reading
`src.config.PipelineConfig.warehouse_path` directly, and falls back to the
default `'data/warehouse.duckdb'` if a settings file cannot be loaded — which
keeps `python -m src.warehouse init` working in any environment.
"""
from __future__ import annotations

import argparse
import contextlib
import logging
import sys
from pathlib import Path
from typing import Iterator

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Default warehouse path resolution (lazy / fault-tolerant)
# ---------------------------------------------------------------------------

def _default_warehouse_path() -> str:
    """
    Resolve the warehouse path from PipelineConfig.warehouse_path's default.

    We import only `PipelineConfig` from `src.config` — that module is
    self-contained.  We do NOT call any config loader here, because legacy
    pipeline modules referenced by config-loading code paths may be broken
    during the Phase 1 → Phase 2 transition.
    """
    try:
        from src.config import PipelineConfig  # local import; avoids package init cost
        return PipelineConfig.__dataclass_fields__["warehouse_path"].default
    except Exception:  # pragma: no cover — defensive fallback
        return "data/warehouse.duckdb"


WAREHOUSE_PATH: str = _default_warehouse_path()


# ---------------------------------------------------------------------------
# Table DDL
# ---------------------------------------------------------------------------

# Business columns of `fact_revenue` mirror the legacy SQL DB 2026 mart
# (63 business cols + audit cols).  `report_period` is prepended as the
# partition key.
_FACT_REVENUE_COLUMNS: list[tuple[str, str]] = [
    # Partition key — always first.
    ("report_period",                   "VARCHAR NOT NULL"),

    # 1-4 Period / date
    ("inv_yyyymm",                      "VARCHAR"),
    ("inv_date",                        "DATE"),
    ("ord_yyyymm",                      "VARCHAR"),
    ("ord_date",                        "DATE"),

    # 5-8 Customer identification
    ("end_cust",                        "VARCHAR"),
    ("bill_to",                         "VARCHAR"),
    ("name",                            "VARCHAR"),
    ("cust_type",                       "VARCHAR"),

    # 9-13 Order references
    ("order_icoe",                      "VARCHAR"),
    ("sales_order",                     "VARCHAR"),
    ("icoe",                            "VARCHAR"),
    ("customer_po",                     "VARCHAR"),
    ("ord_type",                        "VARCHAR"),

    # 14 Invoice
    ("invoice_number",                  "VARCHAR"),

    # 15-20 Product
    ("pc",                              "VARCHAR"),
    ("pg",                              "VARCHAR"),
    ("item_group",                      "VARCHAR"),
    ("item_number",                     "VARCHAR"),
    ("pn_nohyphen",                     "VARCHAR"),
    ("customer_item",                   "VARCHAR"),

    # 21-22 Quantity / value (USD)
    ("qty_invoiced",                    "DOUBLE"),
    ("ext_inv_val",                     "DOUBLE"),

    # 23-26 Ship-to
    ("ship_to",                         "VARCHAR"),
    ("ship_to_cust",                    "VARCHAR"),
    ("ship_to_country",                 "VARCHAR"),
    ("ship_to_city",                    "VARCHAR"),

    # 27-33 Pricing / cost (USD + original currency)
    ("so_price",                        "DOUBLE"),
    ("cost",                            "DOUBLE"),
    ("ext_gm",                          "DOUBLE"),
    ("ext_inv_val_original_currency",   "DOUBLE"),
    ("price_original_currency",         "DOUBLE"),
    ("std_cost_original_currency",      "DOUBLE"),
    ("ext_gm_original_currency",        "DOUBLE"),

    # 34-43 Item / supplier metadata
    ("description",                     "VARCHAR"),
    ("site",                            "VARCHAR"),
    ("emt_supplier",                    "VARCHAR"),
    ("emt_supplier2",                   "VARCHAR"),
    ("emt_type",                        "VARCHAR"),
    ("user_id",                         "VARCHAR"),
    ("item_added",                      "VARCHAR"),
    ("design_group",                    "VARCHAR"),
    ("remarks",                         "VARCHAR"),
    ("exch_rates",                      "DOUBLE"),

    # 44-45 Domain / currency
    ("domain",                          "VARCHAR"),
    ("currency_original",               "VARCHAR"),

    # 46-55 Consol SM / cost breakdown
    ("consol_sm_usd",                   "DOUBLE"),
    ("dm_usd",                          "DOUBLE"),
    ("dl",                              "DOUBLE"),
    ("burden",                          "DOUBLE"),
    ("landing",                         "DOUBLE"),
    ("consol_cost",                     "DOUBLE"),
    ("calc_consol_cost",                "DOUBLE"),
    ("calc_sm",                         "DOUBLE"),
    ("diff_cost",                       "DOUBLE"),
    ("tor_total",                       "DOUBLE"),

    # 56 Date booked
    ("date_booked",                     "VARCHAR"),

    # 57-63 Source / OEM / channel / RE lookups
    ("source",                          "VARCHAR"),
    ("oem_re",                          "VARCHAR"),
    ("billto_cust_name_re",             "VARCHAR"),
    ("channel",                         "VARCHAR"),
    ("country_re",                      "VARCHAR"),
    ("wh_re",                           "VARCHAR"),
    ("prod_series_re",                  "VARCHAR"),

    # Audit columns (after the 63 business columns)
    ("item_cost_match_status",          "VARCHAR"),
    ("country_mapping_status",          "VARCHAR"),
    ("oem_mapping_status",              "VARCHAR"),
    ("item_cost_fx_rate",               "DOUBLE"),
    ("item_cost_fx_rate_status",        "VARCHAR"),
    ("item_cost_total_usd_unit",        "DOUBLE"),

    # Provenance (warehouse-level)
    ("load_run_id",                     "VARCHAR"),
    ("loaded_at",                       "TIMESTAMP"),
]

# `fact_revenue_adjusted` adds misship bookkeeping.  `inv_yyyymm` here is the
# *effective* reporting month (possibly deferred); `original_inv_yyyymm`
# preserves the QAD source month.
_FACT_REVENUE_ADJUSTED_EXTRA: list[tuple[str, str]] = [
    ("original_inv_yyyymm",             "VARCHAR"),
    ("misship_flag",                    "INTEGER"),
    ("misship_source_period",           "VARCHAR"),
    ("rebuild_run_id",                  "VARCHAR"),
    ("rebuilt_at",                      "TIMESTAMP"),
]

# Raw backlog columns — snake_cased from DEFAULT_SCHEMA.order_backlog.
_FACT_BACKLOG_COLUMNS: list[tuple[str, str]] = [
    ("report_period",                   "VARCHAR NOT NULL"),
    ("order_line",                      "VARCHAR"),
    ("sales_order",                     "VARCHAR"),
    ("line",                            "VARCHAR"),
    ("ord_type",                        "VARCHAR"),
    ("due_yyyymm",                      "VARCHAR"),
    ("req_yyyymm",                      "VARCHAR"),
    ("ord_yyyymm",                      "VARCHAR"),
    ("prom_yyyymm",                     "VARCHAR"),
    ("due_date",                        "DATE"),
    ("reqd_date",                       "DATE"),
    ("ord_date",                        "DATE"),
    ("prom_date",                       "DATE"),
    ("end_cust",                        "VARCHAR"),
    ("pc",                              "VARCHAR"),
    ("pg",                              "VARCHAR"),
    ("item_group",                      "VARCHAR"),
    ("item_number",                     "VARCHAR"),
    ("pn_no_hyphen",                    "VARCHAR"),
    ("customer_item",                   "VARCHAR"),
    ("bill_to",                         "VARCHAR"),
    ("customer_name",                   "VARCHAR"),
    ("cust_type",                       "VARCHAR"),
    ("backlog_qty",                     "BIGINT"),
    ("ext_backlog_val_usd",             "DOUBLE"),
    ("buyer_planner",                   "VARCHAR"),
    ("purchase_order",                  "VARCHAR"),
    ("ship_to",                         "VARCHAR"),
    ("ship_to_cust",                    "VARCHAR"),
    ("ship_to_cntry",                   "VARCHAR"),
    ("city",                            "VARCHAR"),
    ("price_usd",                       "DOUBLE"),
    ("std_cost_usd",                    "DOUBLE"),
    ("ext_margin_usd",                  "DOUBLE"),
    ("ext_backlog_val_original",        "DOUBLE"),
    ("price_original",                  "DOUBLE"),
    ("std_cost_original",               "DOUBLE"),
    ("ext_margin_original",             "DOUBLE"),
    ("description",                     "VARCHAR"),
    ("emt_supplier",                    "VARCHAR"),
    ("emt_supplier2",                   "VARCHAR"),
    ("emt_type",                        "VARCHAR"),
    ("remarks",                         "VARCHAR"),
    ("qty_ordered",                     "BIGINT"),
    ("quantity_shipped",                "BIGINT"),
    ("qty_invoiced",                    "BIGINT"),
    ("entered_by",                      "VARCHAR"),
    ("category",                        "VARCHAR"),
    ("exch_rates",                      "DOUBLE"),
    ("domain",                          "VARCHAR"),
    ("currency_original",               "VARCHAR"),
    ("load_run_id",                     "VARCHAR"),
    ("loaded_at",                       "TIMESTAMP"),
]

# Raw GL columns — snake_cased from DEFAULT_SCHEMA.gl.
_FACT_GL_COLUMNS: list[tuple[str, str]] = [
    ("report_period",                   "VARCHAR NOT NULL"),
    ("date",                            "DATE"),
    ("account_code",                    "VARCHAR"),
    ("description",                     "VARCHAR"),
    ("debit",                           "DOUBLE"),
    ("credit",                          "DOUBLE"),
    ("reference",                       "VARCHAR"),
    ("period",                          "VARCHAR"),
    ("journal_type",                    "VARCHAR"),
    ("load_run_id",                     "VARCHAR"),
    ("loaded_at",                       "TIMESTAMP"),
]

# Misship ledger — single cross-month table.  Mirrors the existing
# `data/curated/misship_ledger.parquet` columns; `report_period` equals
# `source_month_yyyymm` (the period whose load wrote this ledger row).
_FACT_MISSHIP_LEDGER_COLUMNS: list[tuple[str, str]] = [
    ("report_period",                   "VARCHAR NOT NULL"),
    ("invoice_number",                  "VARCHAR"),
    ("domain",                          "VARCHAR"),
    ("original_inv_yyyymm",             "VARCHAR"),
    ("effective_inv_yyyymm",            "VARCHAR"),
    ("origin_period",                   "VARCHAR"),
    ("deferred_to_period",              "VARCHAR"),
    ("reason",                          "VARCHAR"),
    ("notes",                           "VARCHAR"),
    ("source_month_yyyymm",             "VARCHAR"),
    ("load_run_id",                     "VARCHAR"),
    ("loaded_at",                       "TIMESTAMP"),
]


# ---------------------------------------------------------------------------
# Dimension (SCD) tables — column layout matches the corresponding xlsx in
# mappings/current/, plus the three SCD bookkeeping columns.
# ---------------------------------------------------------------------------

_SCD_TAIL: list[tuple[str, str]] = [
    ("valid_from_period",               "VARCHAR NOT NULL"),
    ("valid_to_period",                 "VARCHAR"),  # nullable — NULL = currently open
    ("source_sha256",                   "VARCHAR"),
]

_DIM_CUSTOMER_MAPPING_COLUMNS: list[tuple[str, str]] = [
    ("customer_code",                   "VARCHAR NOT NULL"),
    ("customer_name",                   "VARCHAR"),
    ("region",                          "VARCHAR"),
    ("segment",                         "VARCHAR"),
    ("sales_rep",                       "VARCHAR"),
    ("active",                          "VARCHAR"),
] + _SCD_TAIL

_DIM_ITEM_MAPPING_COLUMNS: list[tuple[str, str]] = [
    ("item_code",                       "VARCHAR NOT NULL"),
    ("item_name",                       "VARCHAR"),
    ("product_family",                  "VARCHAR"),
    ("product_line",                    "VARCHAR"),
    ("unit_of_measure",                 "VARCHAR"),
    ("standard_cost",                   "DOUBLE"),
] + _SCD_TAIL

# Source: mappings/current/item_cost_lookup.xlsx
# Business key = (warehouse_code, item_number).
_DIM_ITEM_COST_COLUMNS: list[tuple[str, str]] = [
    ("warehouse_code",                  "VARCHAR NOT NULL"),
    ("item_number",                     "VARCHAR NOT NULL"),
    ("consol_usd_dm_unit",              "DOUBLE"),
    ("consol_usd_dl_unit",              "DOUBLE"),
    ("consol_usd_burden_unit",          "DOUBLE"),
    ("tor_landing_unit",                "DOUBLE"),
    ("tor_total_unit",                  "DOUBLE"),
] + _SCD_TAIL

_DIM_ACCOUNT_MAPPING_COLUMNS: list[tuple[str, str]] = [
    ("account_code",                    "VARCHAR NOT NULL"),
    ("account_name",                    "VARCHAR"),
    ("category",                        "VARCHAR"),
    ("subcategory",                     "VARCHAR"),
    ("reporting_line",                  "VARCHAR"),
    ("active",                          "VARCHAR"),
] + _SCD_TAIL

# No site_mapping.xlsx exists under mappings/current/ today, but DEFAULT_SCHEMA
# defines its column layout.  We honour that shape so a future site mapping
# upload slots in cleanly.
_DIM_SITE_MAPPING_COLUMNS: list[tuple[str, str]] = [
    ("site_code",                       "VARCHAR NOT NULL"),
    ("site_name",                       "VARCHAR"),
    ("region",                          "VARCHAR"),
    ("country",                         "VARCHAR"),
] + _SCD_TAIL

# Source: mappings/current/ItemGroupMapping.xlsx — business key = (pc, pg).
_DIM_ITEM_GROUP_MAPPING_COLUMNS: list[tuple[str, str]] = [
    ("pc",                              "VARCHAR NOT NULL"),
    ("pg",                              "VARCHAR NOT NULL"),
    ("item_group",                      "VARCHAR"),
] + _SCD_TAIL

# Source: mappings/current/BillToExclude.xlsx
# Business key = (domain, bill_to_exclude).
_DIM_BILLTO_EXCLUDE_COLUMNS: list[tuple[str, str]] = [
    ("domain",                          "VARCHAR NOT NULL"),
    ("bill_to_exclude",                 "VARCHAR NOT NULL"),
] + _SCD_TAIL

# Source: mappings/current/CustTypeMapping.xlsx — business key = cust_type.
_DIM_CUST_TYPE_MAPPING_COLUMNS: list[tuple[str, str]] = [
    ("cust_type",                       "VARCHAR NOT NULL"),
    ("channel",                         "VARCHAR"),
] + _SCD_TAIL


# ---------------------------------------------------------------------------
# Validation tables (Phase 9) — emitted by SQLMesh validation_* models.
# Documented here so the schema is discoverable, but SQLMesh's plan/apply
# CREATEs them on first load (the same pattern as fact_revenue et al.).
# Page 5 (Validation UI) can read these to surface "what looks wrong".
# ---------------------------------------------------------------------------

# Source: src/sqlmesh_project/models/validation/validation_excluded_bill_to_revenue.sql
_VALIDATION_EXCLUDED_BILL_TO_COLUMNS: list[tuple[str, str]] = [
    ("report_period",        "VARCHAR NOT NULL"),
    ("period_start",         "DATE"),
    ("inv_yyyymm",           "INTEGER"),
    ("sales_order",          "VARCHAR"),
    ("invoice_number",       "VARCHAR"),
    ("bill_to",              "VARCHAR"),
    ("customer_name",        "VARCHAR"),
    ("ext_inv_val_usd",      "DOUBLE"),
    ("source",               "VARCHAR"),
    ("source_file",          "VARCHAR"),
    ("exclude_rule_domain",  "VARCHAR"),
]

# Source: src/sqlmesh_project/models/validation/validation_missing_item_group_mapping.sql
_VALIDATION_MISSING_ITEM_GROUP_COLUMNS: list[tuple[str, str]] = [
    ("report_period",        "VARCHAR NOT NULL"),
    ("period_start",         "DATE"),
    ("domain",               "VARCHAR"),
    ("source_file",          "VARCHAR"),
    ("missing_map_pc",       "VARCHAR"),
    ("original_pc",          "VARCHAR"),
    ("original_pg",          "VARCHAR"),
    ("row_count",            "BIGINT"),
]


# ---------------------------------------------------------------------------
# Control / audit tables
# ---------------------------------------------------------------------------

_CONTROL_PERIOD_DDL = """
CREATE TABLE IF NOT EXISTS control_period (
    report_period           VARCHAR PRIMARY KEY,
    status                  VARCHAR NOT NULL DEFAULT 'EMPTY'
                              CHECK (status IN ('EMPTY','DRAFT','FINAL')),
    finalized_at            TIMESTAMP,
    finalized_by            VARCHAR,
    last_load_run_id        VARCHAR,
    control_total_revenue   DOUBLE,
    control_total_gl        DOUBLE,
    updated_at              TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""

_AUDIT_RUN_ALLOWED_RUN_TYPES: tuple[str, ...] = (
    "load",
    "adjusted_rebuild",
    "finalize",
    "unfinalize",
    "download",
    "report_refresh",
    "report_refresh_all",
)

_AUDIT_RUN_DDL = """
CREATE TABLE IF NOT EXISTS audit_run (
    run_id                  VARCHAR PRIMARY KEY,
    report_period           VARCHAR NOT NULL,
    run_type                VARCHAR NOT NULL
                              CHECK (run_type IN ('load','adjusted_rebuild','finalize','unfinalize','download','report_refresh','report_refresh_all')),
    started_at              TIMESTAMP NOT NULL,
    ended_at                TIMESTAMP,
    rows_deleted            BIGINT,
    rows_inserted           BIGINT,
    triggered_by_run_id     VARCHAR,
    sha256_inputs_json      VARCHAR,
    notes                   VARCHAR
)
"""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _columns_ddl(name: str, columns: list[tuple[str, str]]) -> str:
    cols_sql = ",\n    ".join(f"{cn} {ct}" for cn, ct in columns)
    return f"CREATE TABLE IF NOT EXISTS {name} (\n    {cols_sql}\n)"


# Ordered (name, ddl) pairs — init_schema runs them in this sequence.
#
# Phase 8 note: the four core fact tables (fact_revenue, fact_revenue_adjusted,
# fact_backlog, fact_gl) are now owned by SQLMesh (src/sqlmesh_project/models/marts/).
# We do NOT pre-create them here; SQLMesh's plan/apply will CREATE them on first
# load.  The column lists above (_FACT_*_COLUMNS) are kept as documentation
# of the expected schema and are referenced by src/adjusted.py.
#
# Tables we still own (DDL'd here): fact_misship_ledger, all dim_*, control_period,
# audit_run.  These are populated by the orchestrator directly (SCD diffs,
# audit log) and are NOT SQLMesh-managed.
def _all_table_ddl() -> list[tuple[str, str]]:
    return [
        ("fact_misship_ledger",     _columns_ddl("fact_misship_ledger", _FACT_MISSHIP_LEDGER_COLUMNS)),
        ("dim_customer_mapping",    _columns_ddl("dim_customer_mapping", _DIM_CUSTOMER_MAPPING_COLUMNS)),
        ("dim_item_mapping",        _columns_ddl("dim_item_mapping", _DIM_ITEM_MAPPING_COLUMNS)),
        ("dim_item_cost",           _columns_ddl("dim_item_cost", _DIM_ITEM_COST_COLUMNS)),
        ("dim_account_mapping",     _columns_ddl("dim_account_mapping", _DIM_ACCOUNT_MAPPING_COLUMNS)),
        ("dim_site_mapping",        _columns_ddl("dim_site_mapping", _DIM_SITE_MAPPING_COLUMNS)),
        ("dim_item_group_mapping",  _columns_ddl("dim_item_group_mapping", _DIM_ITEM_GROUP_MAPPING_COLUMNS)),
        ("dim_billto_exclude",      _columns_ddl("dim_billto_exclude", _DIM_BILLTO_EXCLUDE_COLUMNS)),
        ("dim_cust_type_mapping",   _columns_ddl("dim_cust_type_mapping", _DIM_CUST_TYPE_MAPPING_COLUMNS)),
        # Phase 9 validation tables (validation_excluded_bill_to_revenue,
        # validation_missing_item_group_mapping) are NOT pre-created here.
        # They are owned by SQLMesh — see
        # src/sqlmesh_project/models/validation/*.sql.  SQLMesh's plan/apply
        # CREATEs them on first load.  The expected columns are documented
        # in _VALIDATION_EXCLUDED_BILL_TO_COLUMNS and
        # _VALIDATION_MISSING_ITEM_GROUP_COLUMNS above for reference.
        ("control_period",          _CONTROL_PERIOD_DDL),
        ("audit_run",               _AUDIT_RUN_DDL),
    ]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

@contextlib.contextmanager
def connect(path: str | Path | None = None, read_only: bool = False) -> Iterator["duckdb.DuckDBPyConnection"]:  # type: ignore[name-defined]
    """
    Context manager yielding a duckdb connection to the warehouse.

    Args:
        path: override the warehouse location.  Defaults to `WAREHOUSE_PATH`.
        read_only: if True, opens the database in read-only mode.

    The parent directory of the database file is created automatically.
    """
    import duckdb  # local import — keeps this module importable without duckdb

    db_path = Path(path) if path is not None else Path(WAREHOUSE_PATH)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    conn = duckdb.connect(str(db_path), read_only=read_only)
    try:
        yield conn
    finally:
        conn.close()


def _ensure_audit_download_type(conn) -> None:
    """Make sure audit_run.run_type CHECK allows 'download'.

    Phase 7 added 'download' to the allowed run_type set.  Databases
    initialised before Phase 7 have the CHECK constraint baked into the
    DDL and DuckDB does not currently support modifying an existing
    CHECK constraint in place.  This helper detects pre-Phase-7 tables
    by probing the constraint with a sentinel INSERT/ROLLBACK and, if
    the old constraint is still in force, rebuilds the table.

    Idempotent — safe to call on every init.
    """
    try:
        exists = conn.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_name = 'audit_run'"
        ).fetchone()
    except Exception:
        exists = None
    if not exists:
        return  # table not present yet — the DDL above will create it with the new check

    # Probe: try INSERT + ROLLBACK with run_type='download'.  If the CHECK
    # rejects it, the table predates Phase 7 and needs to be migrated.
    probe_id = "__warehouse_download_check_probe__"
    needs_migration = False
    try:
        conn.execute("BEGIN TRANSACTION")
        try:
            conn.execute(
                "INSERT INTO audit_run (run_id, report_period, run_type, "
                "started_at, ended_at, rows_deleted, rows_inserted) "
                "VALUES (?, ?, 'download', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 0, 0)",
                [probe_id, "0000-00"],
            )
        finally:
            conn.execute("ROLLBACK")
    except Exception as exc:
        # Constraint violation → migrate.  We deliberately swallow the type of
        # exception text since DuckDB constraint errors are surfaced as a
        # generic Exception subclass.
        msg = str(exc).lower()
        if "check" in msg or "constraint" in msg:
            needs_migration = True
        else:
            # Some other error (locked, etc.) — leave the schema alone and
            # let the caller see the real failure later.
            logger.warning(
                "warehouse: could not probe audit_run.run_type check "
                "constraint (%s) — skipping migration.", exc,
            )
            return

    if not needs_migration:
        return

    logger.info(
        "warehouse: migrating audit_run to allow run_type='download' "
        "(rebuilding table to update CHECK constraint)."
    )
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute("CREATE TABLE audit_run__new AS SELECT * FROM audit_run WHERE 1=0")
        # Drop the auto-created table; rebuild from the spec DDL with the
        # correct CHECK constraint.
        conn.execute("DROP TABLE audit_run__new")
        conn.execute("ALTER TABLE audit_run RENAME TO audit_run__old")
        conn.execute(_AUDIT_RUN_DDL)
        conn.execute("INSERT INTO audit_run SELECT * FROM audit_run__old")
        conn.execute("DROP TABLE audit_run__old")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def _ensure_audit_report_types(conn) -> None:
    """Make sure audit_run.run_type CHECK allows the Phase 12 report types.

    Phase 12 added 'report_refresh' and 'report_refresh_all'.  Databases
    initialised before Phase 12 have the older CHECK constraint baked into
    the DDL.  We probe with a sentinel INSERT/ROLLBACK and migrate the
    table by re-creating it with the new constraint when needed.

    Idempotent — safe to call on every init.
    """
    try:
        exists = conn.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_name = 'audit_run'"
        ).fetchone()
    except Exception:
        exists = None
    if not exists:
        return

    probe_id = "__warehouse_report_check_probe__"
    needs_migration = False
    try:
        conn.execute("BEGIN TRANSACTION")
        try:
            conn.execute(
                "INSERT INTO audit_run (run_id, report_period, run_type, "
                "started_at, ended_at, rows_deleted, rows_inserted) "
                "VALUES (?, ?, 'report_refresh', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 0, 0)",
                [probe_id, "0000-00"],
            )
        finally:
            conn.execute("ROLLBACK")
    except Exception as exc:
        msg = str(exc).lower()
        if "check" in msg or "constraint" in msg:
            needs_migration = True
        else:
            logger.warning(
                "warehouse: could not probe audit_run.run_type check "
                "constraint for report types (%s) — skipping migration.", exc,
            )
            return

    if not needs_migration:
        return

    logger.info(
        "warehouse: migrating audit_run to allow run_type='report_refresh' "
        "and 'report_refresh_all' (rebuilding table)."
    )
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute("ALTER TABLE audit_run RENAME TO audit_run__old")
        conn.execute(_AUDIT_RUN_DDL)
        conn.execute("INSERT INTO audit_run SELECT * FROM audit_run__old")
        conn.execute("DROP TABLE audit_run__old")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def init_schema(conn) -> list[str]:
    """
    Idempotent CREATE TABLE IF NOT EXISTS for every spec'd table.

    Returns the list of table names that the DDL targets.  Safe to call
    repeatedly on the same database.
    """
    tables: list[str] = []
    for table_name, ddl in _all_table_ddl():
        conn.execute(ddl)
        tables.append(table_name)
    # Phase 7 migration — has to run AFTER the CREATE-IF-NOT-EXISTS pass
    # because we only need to migrate when the table already existed under
    # the older (Phase 1–6) CHECK constraint.
    _ensure_audit_download_type(conn)
    # Phase 12 migration — adds 'report_refresh' / 'report_refresh_all'.
    _ensure_audit_report_types(conn)
    logger.info("warehouse: init_schema applied %d table DDLs", len(tables))
    return tables


def period_status(conn, period: str) -> str:
    """
    Return the lifecycle status for `period` ('YYYY-MM').

    Returns 'EMPTY' if no row exists.  Possible return values: 'EMPTY',
    'DRAFT', 'FINAL'.
    """
    row = conn.execute(
        "SELECT status FROM control_period WHERE report_period = ?",
        [period],
    ).fetchone()
    return row[0] if row else "EMPTY"


def assert_writable(conn, period: str) -> None:
    """
    Raise `ValueError` if `period` is FINAL.

    Phase 2 load code should call this before any DELETE / INSERT on
    fact_revenue / fact_backlog / fact_gl / fact_misship_ledger.  Note that
    `fact_revenue_adjusted` is intentionally exempt — adjusted is derived and
    may be rebuilt even for FINAL periods (only the immutable source facts
    require the write guard).
    """
    status = period_status(conn, period)
    if status == "FINAL":
        raise ValueError(
            f"report_period {period!r} is FINAL — refuse to write. "
            "Run an unfinalize step first if this is intentional."
        )


# ---------------------------------------------------------------------------
# Phase 4 — finalize / unfinalize / mapping diff preview
# ---------------------------------------------------------------------------

def _ensure_mapping_sha_column(conn) -> None:
    """ALTER TABLE control_period ADD COLUMN mapping_sha256_json if missing.

    DuckDB supports ADD COLUMN IF NOT EXISTS in newer versions; we wrap in
    try/except for older versions and existing-column races.
    """
    try:
        conn.execute(
            "ALTER TABLE control_period "
            "ADD COLUMN IF NOT EXISTS mapping_sha256_json VARCHAR"
        )
    except Exception:
        # Older DuckDB (< IF NOT EXISTS support) — try a plain ADD and swallow.
        try:
            conn.execute("ALTER TABLE control_period ADD COLUMN mapping_sha256_json VARCHAR")
        except Exception:
            pass  # already exists


def finalize_period(period: str, user: str, config) -> dict:
    """
    Set control_period.status='FINAL' for `period`, recording finalized_at,
    finalized_by, and the SHA256 of every mappings/current/*.xlsx file.

    Insert audit_run row run_type='finalize'.

    Args:
        period: 'YYYY-MM'.
        user: identifier of the actor performing the finalize.
        config: PipelineConfig or dict — used to resolve mappings_current_dir.

    Returns:
        dict with keys: run_id, period, status, finalized_at, mapping_sha256.

    Raises:
        ValueError if status is already FINAL or period doesn't exist in
        control_period.
    """
    import hashlib
    import json
    import uuid
    from datetime import datetime as _dt

    cfg_dict = config.to_dict() if hasattr(config, "to_dict") else config
    paths = cfg_dict.get("paths", {}) if isinstance(cfg_dict, dict) else {}
    mappings_dir = Path(paths.get("mappings_current_dir", "mappings/current"))

    run_id = str(uuid.uuid4())
    started_at = _dt.now()

    with connect() as conn:
        init_schema(conn)
        _ensure_mapping_sha_column(conn)

        row = conn.execute(
            "SELECT status FROM control_period WHERE report_period = ?",
            [period],
        ).fetchone()
        if not row:
            raise ValueError(
                f"period {period!r} does not exist in control_period — "
                "load it first before finalizing."
            )
        if row[0] == "FINAL":
            raise ValueError(f"period {period!r} is already FINAL.")

        # SHA every xlsx under mappings/current/
        sha_map: dict[str, str] = {}
        if mappings_dir.exists():
            for p in sorted(mappings_dir.glob("*.xlsx")):
                h = hashlib.sha256()
                with p.open("rb") as fh:
                    for chunk in iter(lambda: fh.read(65536), b""):
                        h.update(chunk)
                sha_map[p.name] = h.hexdigest()

        sha_json = json.dumps(sha_map, sort_keys=True)
        now = _dt.now()

        conn.execute("BEGIN TRANSACTION")
        try:
            conn.execute(
                """
                UPDATE control_period
                   SET status = 'FINAL',
                       finalized_at = ?,
                       finalized_by = ?,
                       mapping_sha256_json = ?,
                       updated_at = ?
                 WHERE report_period = ?
                """,
                [now, user, sha_json, now, period],
            )
            conn.execute(
                """
                INSERT INTO audit_run
                  (run_id, report_period, run_type, started_at, ended_at,
                   rows_deleted, rows_inserted, sha256_inputs_json, notes)
                VALUES (?, ?, 'finalize', ?, CURRENT_TIMESTAMP, 0, 0, ?, ?)
                """,
                [run_id, period, started_at, sha_json, f"finalized_by={user}"],
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    return {
        "run_id": run_id,
        "period": period,
        "status": "FINAL",
        "finalized_at": now.isoformat(),
        "finalized_by": user,
        "mapping_sha256": sha_map,
    }


def unfinalize_period(period: str, user: str, reason: str, config) -> dict:
    """
    Set control_period.status='DRAFT' for `period`.

    Insert audit_run row with run_type='unfinalize' and the reason in notes.

    Raises:
        ValueError if status is not FINAL.
    """
    import uuid
    from datetime import datetime as _dt

    run_id = str(uuid.uuid4())
    started_at = _dt.now()

    with connect() as conn:
        init_schema(conn)
        _ensure_mapping_sha_column(conn)

        row = conn.execute(
            "SELECT status FROM control_period WHERE report_period = ?",
            [period],
        ).fetchone()
        if not row:
            raise ValueError(
                f"period {period!r} does not exist in control_period."
            )
        if row[0] != "FINAL":
            raise ValueError(
                f"period {period!r} is not FINAL (current status={row[0]!r}) — "
                "cannot unfinalize."
            )

        now = _dt.now()
        notes = f"unfinalized_by={user}; reason={reason or '(no reason given)'}"

        conn.execute("BEGIN TRANSACTION")
        try:
            conn.execute(
                """
                UPDATE control_period
                   SET status = 'DRAFT',
                       finalized_at = NULL,
                       finalized_by = NULL,
                       updated_at = ?
                 WHERE report_period = ?
                """,
                [now, period],
            )
            conn.execute(
                """
                INSERT INTO audit_run
                  (run_id, report_period, run_type, started_at, ended_at,
                   rows_deleted, rows_inserted, sha256_inputs_json, notes)
                VALUES (?, ?, 'unfinalize', ?, CURRENT_TIMESTAMP, 0, 0, ?, ?)
                """,
                [run_id, period, started_at, None, notes],
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    return {
        "run_id": run_id,
        "period": period,
        "status": "DRAFT",
        "unfinalized_by": user,
        "reason": reason,
    }


def preview_mapping_diff(period: str, config) -> dict[str, dict]:
    """
    READ-ONLY preview of the SCD diff that would be applied for each mapping.

    For each MappingSpec registered in src.load, reads
    mappings/current/<file>.xlsx, compares it against the currently-open rows
    in the corresponding dim_*_mapping table, and returns a summary:

      {
        '<mapping_table>': {
            'filename':     str,
            'new':          int,
            'changed':      int,
            'removed':      int,
            'new_rows':     [up to 10 dicts of new business-key + attrs],
            'changed_rows': [up to 10 dicts of {key, before, after}],
            'removed_rows': [up to 10 dicts of old business-key + attrs],
        },
        ...
      }

    No SCD writes are performed.  The connection is opened read_only.
    """
    # Lazy import to avoid circulars; load.py imports warehouse.py.
    from src.load import (
        _MAPPING_REGISTRY,
        _is_null,
        _prepare_source_frame,
        _read_mapping_xlsx,
        _row_to_keytuple,
        _values_equal,
    )

    cfg_dict = config.to_dict() if hasattr(config, "to_dict") else config
    paths = cfg_dict.get("paths", {}) if isinstance(cfg_dict, dict) else {}
    mappings_dir = Path(paths.get("mappings_current_dir", "mappings/current"))

    summary: dict[str, dict] = {}

    with connect(read_only=True) as conn:
        for spec in _MAPPING_REGISTRY:
            entry: dict = {
                "filename": spec.filename,
                "new": 0,
                "changed": 0,
                "removed": 0,
                "new_rows": [],
                "changed_rows": [],
                "removed_rows": [],
                "missing_file": False,
            }
            src_path = mappings_dir / spec.filename
            if not src_path.exists():
                entry["missing_file"] = True
                summary[spec.table] = entry
                continue

            src = _read_mapping_xlsx(src_path, col_renames=spec.col_renames)
            src = _prepare_source_frame(src, spec)

            select_cols_csv = ", ".join(spec.business_keys)
            if spec.attr_cols:
                select_cols_csv += ", " + ", ".join(spec.attr_cols)
            open_rows = conn.execute(
                f"SELECT {select_cols_csv} FROM {spec.table} "
                f"WHERE valid_to_period IS NULL"
            ).pl()

            open_by_key: dict[tuple, dict] = {}
            for row in open_rows.iter_rows(named=True):
                open_by_key[_row_to_keytuple(row, spec.business_keys)] = {
                    c: (None if _is_null(row[c]) else row[c])
                    for c in spec.attr_cols
                }

            src_by_key: dict[tuple, dict] = {}
            for row in src.iter_rows(named=True):
                src_by_key[_row_to_keytuple(row, spec.business_keys)] = {
                    c: (None if _is_null(row[c]) else row[c])
                    for c in spec.attr_cols
                }

            def _vals_equal(a: dict, b: dict, attrs=spec.attr_cols) -> bool:
                return all(_values_equal(a.get(c), b.get(c)) for c in attrs)

            new_keys = set(src_by_key) - set(open_by_key)
            removed_keys = set(open_by_key) - set(src_by_key)
            common_keys = set(src_by_key) & set(open_by_key)

            for k in new_keys:
                entry["new"] += 1
                if len(entry["new_rows"]) < 10:
                    row_dict = {bk: kv for bk, kv in zip(spec.business_keys, k)}
                    row_dict.update(src_by_key[k])
                    entry["new_rows"].append(row_dict)

            for k in removed_keys:
                entry["removed"] += 1
                if len(entry["removed_rows"]) < 10:
                    row_dict = {bk: kv for bk, kv in zip(spec.business_keys, k)}
                    row_dict.update(open_by_key[k])
                    entry["removed_rows"].append(row_dict)

            for k in common_keys:
                if _vals_equal(open_by_key[k], src_by_key[k]):
                    continue
                entry["changed"] += 1
                if len(entry["changed_rows"]) < 10:
                    key_dict = {bk: kv for bk, kv in zip(spec.business_keys, k)}
                    entry["changed_rows"].append({
                        "key": key_dict,
                        "before": dict(open_by_key[k]),
                        "after": dict(src_by_key[k]),
                    })

            summary[spec.table] = entry

    return summary


def apply_mapping_diff(period: str, config) -> dict[str, dict]:
    """
    Apply the SCD diff transaction for the given period.

    Reuses `src.load._apply_scd_diff` for each registered mapping inside a
    single transaction.  This is the same routine `load_period` invokes when
    update_mappings=True — Phase 4 simply exposes it as a standalone verb so
    the UI can split mapping promotion from the rest of the load.

    Returns:
        Mapping of {dim_table: {'inserted', 'changed', 'closed_missing',
                                'in_place_updated', 'noop'}}.
    """
    from src.load import _MAPPING_REGISTRY, _apply_scd_diff

    cfg_dict = config.to_dict() if hasattr(config, "to_dict") else config
    paths = cfg_dict.get("paths", {}) if isinstance(cfg_dict, dict) else {}
    mappings_dir = Path(paths.get("mappings_current_dir", "mappings/current"))

    results: dict[str, dict] = {}
    with connect() as conn:
        init_schema(conn)
        assert_writable(conn, period)
        conn.execute("BEGIN TRANSACTION")
        try:
            for spec in _MAPPING_REGISTRY:
                stats = _apply_scd_diff(conn, spec, period, mappings_dir)
                results[spec.table] = {
                    "inserted": stats.inserted,
                    "changed": stats.updated_attrs,
                    "closed_missing": stats.closed_missing,
                    "in_place_updated": stats.in_place_updated,
                    "noop": stats.noop,
                }
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    return results


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def _cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.warehouse",
        description="Warehouse maintenance commands.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Create all warehouse tables if they don't exist.")
    p_init.add_argument(
        "--path",
        default=None,
        help=f"Warehouse path (defaults to {WAREHOUSE_PATH!r}).",
    )

    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    if args.command == "init":
        target = args.path or WAREHOUSE_PATH
        with connect(target) as conn:
            tables = init_schema(conn)
        print(f"warehouse initialised at {target}")
        print("tables: " + ", ".join(tables))
        return 0

    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    sys.exit(_cli())
