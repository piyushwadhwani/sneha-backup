"""
SQLMesh orchestrator for the warehouse-backed reporting-automation pipeline.

This module is the adapter between the in-memory prepared DataFrames produced
by `src.prepare_data.prepare()` and the SQLMesh project under
`src/sqlmesh_project/`.  SQLMesh owns the SQL transformation lineage and the
four fact-table materialisations (fact_revenue, fact_revenue_adjusted,
fact_backlog, fact_gl); this module wires inputs in, drives ctx.plan(), and
writes audit/control rows.

Flow
----
1. df_dict = prepare_data.prepare(period, config)   - in-memory DataFrames.
2. With warehouse.connect():
     a. assert_writable(period)
     b. If update_mappings: SCD-diff every mapping in mappings/current/ via
        warehouse.apply_mapping_diff (reuses src.load._apply_scd_diff).
     c. Register raw_revenue, raw_backlog, raw_gl, raw_item_cost as DuckDB
        TABLES (not views) carrying a report_period column.  Register the
        non-SCD reference lookups (raw_customer_oem etc.) similarly.
     d. UPSERT fact_misship_ledger rows from df_dict['misship'].
3. Configure SQLMesh Context targeting data/warehouse.duckdb with state in
   data/sqlmesh_state.duckdb, period override.
4. For fact_revenue / fact_backlog / fact_gl: ctx.plan with select_models
   restricted to those marts + their upstream dependencies, auto_apply=True.
5. For fact_revenue_adjusted: compute affected_periods (current ∪ all ledger
   origin/deferred_to), run ctx.plan with start/end covering all those periods.
6. INSERT audit_run rows (1 'load' + N 'adjusted_rebuild' chained via
   triggered_by_run_id) and UPSERT control_period (DRAFT, totals).

CLI
---
    python -m src.run_sqlmesh <YYYY-MM> [--no-update-mappings] [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import types
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import polars as pl

# SQLMesh 0.x imports `sqlmesh.magics` (which pulls in IPython.magic_arguments)
# at plan() time.  IPython's module rejects Python 3.12+ union-type hints in
# argparse `type=` calls.  Registering a stub module prevents the broken import
# without affecting plan/apply behaviour.
_magics_stub = types.ModuleType("sqlmesh.magics")
_magics_stub.__file__ = "<stub>"
sys.modules.setdefault("sqlmesh.magics", _magics_stub)

# Python 3.14 removed `ast.Str` (deprecated since 3.8) but SQLMesh 0.234's
# `normalize_source()` still checks `isinstance(node, ast.Str)` when stripping
# function docstrings during macro serialization.  We re-alias `ast.Str` to
# `ast.Constant` (the modern replacement) so the isinstance check returns
# True for string constants in macro source.  Safe no-op on older Pythons
# that already define ast.Str.
import ast as _ast
if not hasattr(_ast, "Str"):
    _ast.Str = _ast.Constant  # type: ignore[attr-defined]

from src import warehouse
from src.config import PipelineConfig, load_config
from src.prepare_data import prepare as prepare_data

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
SQLMESH_PROJECT_DIR = REPO_ROOT / "src" / "sqlmesh_project"
WAREHOUSE_DUCKDB = REPO_ROOT / "data" / "warehouse.duckdb"
SQLMESH_STATE_DUCKDB = REPO_ROOT / "data" / "sqlmesh_state.duckdb"

# Mart models owned by SQLMesh.  Order matters for select_models lineage.
_PER_PERIOD_MARTS: tuple[str, ...] = (
    "main.fact_revenue",
    "main.fact_backlog",
    "main.fact_gl",
)
_ADJUSTED_MART = "main.fact_revenue_adjusted"

# FULL-kind staging models that read externally-registered raw_* tables.
# SQLMesh can't change-detect the raw_* inputs (they're CREATE TABLE AS SELECT
# from polars DataFrames each run), so without an explicit restate it serves
# the values materialised on the first run -- even after mappings/current/*
# files change.  Restate them on every run so CSV/xlsx edits flow through.
_STAGING_MODELS: tuple[str, ...] = (
    "main.map_bill_to_exclude",
    "main.map_billto_customer",
    "main.map_cost_multiplier",
    "main.map_country_reporting",
    "main.map_customer_oem",
    "main.map_item_cost",
    "main.map_item_cost_fx_rates",
    "main.map_item_group",
    "main.map_warehouse_reporting",
    "main.stg_item_cost",
    "main.stg_misship_ledger",
    "main.stg_revenue",
)

# Phase 9: validation marts.  These are INCREMENTAL_BY_TIME_RANGE on period_start,
# restated alongside the per-period marts so the warehouse always reflects the
# current load.  Mart views (curated_revenue, curated_revenue_monthly,
# curated_revenue_ytd, mart_customer_con_*, ytd_revenue_by_*) are not listed
# here because they are VIEWs and re-resolve lazily on each SELECT.
_VALIDATION_MARTS: tuple[str, ...] = (
    "main.validation_excluded_bill_to_revenue",
    "main.validation_missing_item_group_mapping",
)


# Non-SCD reference lookup files under mappings/current/.  Registered as
# raw_* tables in the warehouse DuckDB before plan() so the SQLMesh map_*
# staging models can read them.
_REFERENCE_LOOKUPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("raw_customer_oem",        "customer_oem_lookup.xlsx",   ("end_cust_key", "oem_re")),
    ("raw_billto_customer",     "billto_customer_lookup.xlsx", ("bill_to_key", "billto_cust_name_re")),
    ("raw_country",             "country_lookup.xlsx",         ("ship_to_country_key", "country_re")),
    ("raw_wh_cost_mult",        "wh_cost_multiplier.xlsx",     ("emt_supplier2", "multiplier")),
    ("raw_wh_reporting",        "wh_reporting_lookup.xlsx",    ("emt_supplier2", "wh_re")),
)

# Built-in FX defaults (used when mappings/current/map_item_cost_fx_rates.csv is absent).
_ITEM_COST_FX_DEFAULTS: list[tuple[str, float, str]] = [
    ("HSIOVTNM", 1.0,    "Item-cost currency is already USD"),
    ("HSIOCHN",  0.1412, "China item-cost local-to-USD (workbook 2026)"),
    ("HSIOCFC",  0.1412, "FOC item-cost local-to-USD (workbook 2026)"),
    ("HSIOIN",   0.0119, "India item-cost local-to-USD (workbook 2026)"),
    ("DEFAULT",  1.0,    "Default fallback rate"),
]


# ---------------------------------------------------------------------------
# Result container
# ---------------------------------------------------------------------------

@dataclass
class RunResult:
    run_id: str
    period: str
    rows_inserted: dict[str, int] = field(default_factory=dict)
    rows_deleted: dict[str, int] = field(default_factory=dict)
    scd_stats: list = field(default_factory=list)  # ScdDiffStats from src.load
    affected_periods: list[str] = field(default_factory=list)
    sha256_inputs: dict[str, str] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _normalise_columns(df: pl.DataFrame) -> pl.DataFrame:
    """Snake-case columns (mirrors prepare_data._sanitize_col)."""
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
    if rename_map:
        df = df.rename(rename_map)
    return df


def _register_table(conn, name: str, df: pl.DataFrame) -> None:
    """CREATE OR REPLACE TABLE main.<name> AS SELECT * FROM <df>.

    SQLMesh sees tables (not views) better when reading from the source DB,
    so we materialise the polars DataFrame into a concrete table each run.
    """
    conn.register(f"_df_{name}", df)
    conn.execute(f"DROP TABLE IF EXISTS main.{name}")
    conn.execute(f"CREATE TABLE main.{name} AS SELECT * FROM _df_{name}")
    conn.unregister(f"_df_{name}")


def _stamp_report_period(df: pl.DataFrame, period: str) -> pl.DataFrame:
    """Return a copy of df with a report_period VARCHAR column prepended."""
    if df is None or df.is_empty():
        # Empty placeholder with at least report_period so SQL doesn't break
        return pl.DataFrame(schema={"report_period": pl.Utf8})
    out = df.with_columns(pl.lit(period).alias("report_period"))
    # Move report_period to first column for readability
    cols = ["report_period"] + [c for c in out.columns if c != "report_period"]
    return out.select(cols)


def _strip_string_cells(df: pl.DataFrame) -> pl.DataFrame:
    """Strip whitespace from every string column (matches the legacy
    object-dtype `.str.strip()` pass)."""
    string_cols = [c for c, dt in zip(df.columns, df.dtypes) if dt == pl.Utf8]
    if string_cols:
        df = df.with_columns([pl.col(c).str.strip_chars() for c in string_cols])
    return df


def _register_reference_lookups(conn, mappings_dir: Path) -> dict[str, str]:
    """Register the small non-SCD reference lookups as warehouse tables.

    Returns {table_name: source_path or "(empty)"} for logging.
    """
    info: dict[str, str] = {}
    for table_name, filename, default_cols in _REFERENCE_LOOKUPS:
        path = mappings_dir / filename
        if path.exists():
            df = pl.read_excel(path)
            df = _normalise_columns(df)
            df = _strip_string_cells(df)
            info[table_name] = str(path)
        else:
            df = pl.DataFrame(schema={c: pl.Utf8 for c in default_cols})
            info[table_name] = "(empty)"
        _register_table(conn, table_name, df)
    return info


def _register_fx_rates(conn, mappings_dir: Path) -> None:
    """Register raw_item_cost_fx_rates from CSV or built-in defaults."""
    csv_path = mappings_dir / "map_item_cost_fx_rates.csv"
    if csv_path.exists():
        df = pl.read_csv(csv_path)
        # Lower-case + strip column names
        rename_map = {c: c.strip().lower() for c in df.columns}
        df = df.rename(rename_map)
        exprs = [
            pl.col("domain").cast(pl.Utf8).str.strip_chars().str.to_uppercase().alias("domain"),
            pl.col("item_cost_fx_rate").cast(pl.Float64, strict=False).alias("item_cost_fx_rate"),
        ]
        if "currency_note" in df.columns:
            exprs.append(pl.col("currency_note").cast(pl.Utf8).str.strip_chars().alias("currency_note"))
        df = df.with_columns(exprs)
    else:
        df = pl.DataFrame({
            "domain":             [r[0] for r in _ITEM_COST_FX_DEFAULTS],
            "item_cost_fx_rate":  [r[1] for r in _ITEM_COST_FX_DEFAULTS],
            "currency_note":      [r[2] for r in _ITEM_COST_FX_DEFAULTS],
        })
    _register_table(conn, "raw_item_cost_fx_rates", df)


_LEDGER_SCHEMA = {
    "report_period":         pl.Utf8,
    "invoice_number":        pl.Utf8,
    "domain":                pl.Utf8,
    "original_inv_yyyymm":   pl.Utf8,
    "effective_inv_yyyymm":  pl.Utf8,
    "origin_period":         pl.Utf8,
    "deferred_to_period":    pl.Utf8,
    "reason":                pl.Utf8,
    "notes":                 pl.Utf8,
    "source_month_yyyymm":   pl.Utf8,
    "load_run_id":           pl.Utf8,
    "loaded_at":             pl.Datetime,
}


def _misship_df_to_ledger_rows(
    df: pl.DataFrame,
    period: str,
    run_id: str,
) -> pl.DataFrame:
    """Convert raw misship.xlsx DataFrame to fact_misship_ledger rows.

    Mirrors src.load._misship_df_to_ledger_rows so the warehouse ledger keeps
    the same shape it had under Phase 2.
    """
    if df is None or df.is_empty():
        return pl.DataFrame(schema=_LEDGER_SCHEMA)

    # Lowercase + strip column names (preserves the legacy behaviour)
    rename_map = {c: str(c).strip().lower() for c in df.columns}
    df = df.rename(rename_map)
    cols = list(df.columns)

    def _resolve(name: str) -> str | None:
        target = name.strip().lower()
        for c in cols:
            if c == target:
                return c
        for c in cols:
            if target in c:
                return c
        return None

    def _str_series(name: str) -> pl.Series:
        c = _resolve(name)
        if c is None:
            return pl.Series(name, [""] * df.height, dtype=pl.Utf8)
        return (
            df.get_column(c).cast(pl.Utf8).fill_null("").str.strip_chars()
        ).alias(name)

    inv = _str_series("invoice_number").str.to_uppercase()
    eff_raw = _str_series("effective_month")
    dom = _str_series("domain").str.to_uppercase()
    orig_raw = _str_series("original_month")
    reason = _str_series("reason")
    notes = _str_series("notes")

    def _to_yyyy_mm(s: str | None) -> str:
        s = (s or "").strip()
        if not s:
            return ""
        if len(s) == 7 and s[4] == "-":
            return s
        if len(s) == 6 and s.isdigit():
            return f"{s[:4]}-{s[4:]}"
        return ""

    eff = eff_raw.map_elements(_to_yyyy_mm, return_dtype=pl.Utf8)
    orig = orig_raw.map_elements(_to_yyyy_mm, return_dtype=pl.Utf8)
    # Where orig is empty string, default to period
    orig = pl.Series(
        "original_inv_yyyymm",
        [period if (v is None or v == "") else v for v in orig.to_list()],
        dtype=pl.Utf8,
    )

    n = df.height
    period_yyyymm = period.replace("-", "")
    now = datetime.now()
    out = pl.DataFrame({
        "report_period":         [period] * n,
        "invoice_number":        inv.to_list(),
        "domain":                dom.to_list(),
        "original_inv_yyyymm":   orig.to_list(),
        "effective_inv_yyyymm":  eff.to_list(),
        "origin_period":         orig.to_list(),
        "deferred_to_period":    eff.to_list(),
        "reason":                reason.to_list(),
        "notes":                 notes.to_list(),
        "source_month_yyyymm":   [period_yyyymm] * n,
        "load_run_id":           [run_id] * n,
        "loaded_at":             [now] * n,
    }, schema=_LEDGER_SCHEMA)
    out = out.filter(pl.col("invoice_number") != "")
    return out


# ---------------------------------------------------------------------------
# Affected periods (for fact_revenue_adjusted rebuild scope)
# ---------------------------------------------------------------------------

def compute_affected_periods(conn, current_period: str) -> list[str]:
    """Return the set of report_periods that need adjusted rebuild.

    Scope: current_period UNION every distinct origin_period and
    deferred_to_period in fact_misship_ledger.  Conservative but always
    correct - any (origin, deferred_to) combination currently in the ledger
    could have shifted, so each such period needs a fresh projection.
    """
    result: set[str] = {current_period}
    rows = conn.execute(
        """
        SELECT DISTINCT p FROM (
          SELECT origin_period      AS p FROM fact_misship_ledger
          UNION
          SELECT deferred_to_period AS p FROM fact_misship_ledger
        ) WHERE p IS NOT NULL AND TRIM(p) <> ''
        """
    ).fetchall()
    for (p,) in rows:
        result.add(str(p).strip())
    return sorted(result)


def _period_to_date(period: str) -> str:
    """'2026-04' -> '2026-04-01' (DATE literal compatible)."""
    return f"{period}-01"


def _ytd_start_for(period: str) -> str:
    """'YYYY-MM' -> 'YYYY-01' (January of the same fiscal year).

    The YTD window is January-of-year through @period inclusive.  This matches
    the legacy @ytd_start_yyyymm() macro behaviour from origin/main.
    """
    year = period.split("-", 1)[0]
    return f"{year}-01"


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def run_sqlmesh_transform(
    period: str,
    config,
    *,
    update_mappings: bool = True,
    affected_periods_for_adjusted: list[str] | None = None,
    dry_run: bool = False,
) -> RunResult:
    """
    Orchestrate the SQLMesh-based transform for one report_period.

    Args:
        period: YYYY-MM
        config: PipelineConfig or dict
        update_mappings: When True, apply SCD diff for all mappings/current/*.xlsx.
        affected_periods_for_adjusted: Override the computed set of periods
            for fact_revenue_adjusted rebuild.  When None, computed automatically.
        dry_run: When True, run SQLMesh in plan-only (no_auto_apply, no_prompts)
            mode; no audit/control rows are written.
    """
    run_id = str(uuid.uuid4())
    started_at = datetime.now()
    result = RunResult(run_id=run_id, period=period)

    cfg_dict = config.to_dict() if hasattr(config, "to_dict") else config
    paths = cfg_dict.get("paths", {})
    mappings_dir = Path(paths.get("mappings_current_dir", "mappings/current"))

    logger.info("run_sqlmesh_transform %s: run_id=%s", period, run_id)

    # ------------------------------------------------------------------
    # 1. prepare_data
    # ------------------------------------------------------------------
    df_dict = prepare_data(period, config)

    # ------------------------------------------------------------------
    # 2. Open warehouse, do SCD diffs + register inputs + write ledger
    # ------------------------------------------------------------------
    import hashlib

    def _sha256(p: Path) -> str:
        h = hashlib.sha256()
        with p.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    with warehouse.connect() as conn:
        warehouse.init_schema(conn)
        warehouse.assert_writable(conn, period)

        # 2a. SCD diff
        if update_mappings:
            # Reuse the SCD logic from src.load (already battle-tested).
            from src.load import _MAPPING_REGISTRY, _apply_scd_diff

            conn.execute("BEGIN TRANSACTION")
            try:
                for spec in _MAPPING_REGISTRY:
                    src_path = mappings_dir / spec.filename
                    if src_path.exists():
                        result.sha256_inputs[spec.filename] = _sha256(src_path)
                    stats = _apply_scd_diff(conn, spec, period, mappings_dir)
                    result.scd_stats.append(stats)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

        # 2b. Register raw_* tables (stamped with report_period)
        _register_table(conn, "raw_revenue",   _stamp_report_period(df_dict["revenue"],   period))
        _register_table(conn, "raw_backlog",   _stamp_report_period(df_dict["backlog"],   period))
        _register_table(conn, "raw_gl",        _stamp_report_period(df_dict["gl"],        period))
        _register_table(conn, "raw_item_cost", _stamp_report_period(df_dict["item_cost"], period))

        # 2c. Non-SCD reference lookups
        _register_reference_lookups(conn, mappings_dir)
        _register_fx_rates(conn, mappings_dir)

        # 2d. fact_misship_ledger UPSERT
        ledger_df = _misship_df_to_ledger_rows(df_dict["misship"], period, run_id)
        period_yyyymm = period.replace("-", "")
        conn.execute(
            "DELETE FROM fact_misship_ledger WHERE source_month_yyyymm = ?",
            [period_yyyymm],
        )
        if not ledger_df.is_empty():
            conn.register("v_misship_rows", ledger_df)
            conn.execute("INSERT INTO fact_misship_ledger SELECT * FROM v_misship_rows")
            conn.unregister("v_misship_rows")
        result.rows_inserted["fact_misship_ledger"] = conn.execute(
            "SELECT COUNT(*) FROM fact_misship_ledger WHERE source_month_yyyymm = ?",
            [period_yyyymm],
        ).fetchone()[0]

    # ------------------------------------------------------------------
    # 3. SQLMesh plan/apply
    # ------------------------------------------------------------------
    import sqlmesh
    from sqlmesh.core.config import Config as SMConfig
    from sqlmesh.core.config import DuckDBConnectionConfig, GatewayConfig, ModelDefaultsConfig

    gateway = GatewayConfig(
        connection=DuckDBConnectionConfig(database=str(WAREHOUSE_DUCKDB)),
        state_connection=DuckDBConnectionConfig(database=str(SQLMESH_STATE_DUCKDB)),
    )
    ytd_start = _ytd_start_for(period)
    sm_config = SMConfig(
        project="reporting_automation",
        gateways={"default": gateway},
        default_gateway="default",
        model_defaults=ModelDefaultsConfig(dialect="duckdb"),
        variables={
            "period":        period,
            "period_yyyymm": int(period.replace("-", "")),
            "period_start":  _period_to_date(period),
            # Phase 9: YTD anchor used by curated_revenue_monthly,
            # curated_revenue_ytd, and the @ytd_start_yyyymm() macro.
            # Defaults to January of @period's fiscal year.
            "ytd_start":     ytd_start,
        },
    )

    # affected periods for adjusted
    with warehouse.connect() as conn:
        affected = affected_periods_for_adjusted or compute_affected_periods(conn, period)
    result.affected_periods = affected
    adjusted_start = _period_to_date(min(affected))
    adjusted_end = _period_to_date(max(affected))

    ctx = sqlmesh.Context(paths=str(SQLMESH_PROJECT_DIR), config=sm_config)

    try:
        # First-run bootstrap: if the prod environment doesn't have these models
        # yet, an initial plan without start/end is required to register them.
        # Subsequent runs use restate_models to force a per-period rebuild.
        try:
            prod_env = ctx.state_sync.get_environment("prod")
        except Exception:
            prod_env = None
        if prod_env is None:
            logger.info("ctx.plan: initial bootstrap (no restatement) to register models")
            ctx.plan(no_prompts=True, auto_apply=True)

        if dry_run:
            logger.info("dry_run=True: invoking ctx.plan(no_auto_apply, no_prompts)")
            plan = ctx.plan(
                no_prompts=True,
                no_auto_apply=True,
            )
            result.rows_inserted["dry_run_plan_repr"] = 0  # placeholder
            return result

        # 3-pre. Restate FULL staging models that read externally-registered raw_*
        # tables.  SQLMesh has no way to detect that the raw_* inputs changed
        # (they're DataFrames registered as tables by this script), so without
        # this step the staging views keep serving the values that were
        # materialised on the very first run -- mapping/CSV/xlsx edits would
        # silently fail to propagate.
        logger.info("ctx.plan: restate staging models %s", list(_STAGING_MODELS))
        ctx.plan(
            restate_models=list(_STAGING_MODELS),
            no_prompts=True,
            auto_apply=True,
            start=_period_to_date(period),
            end=_period_to_date(period),
        )

        # 3a. Plan + apply for per-period marts (fact_revenue, fact_backlog, fact_gl).
        # `restate_models` forces SQLMesh to rebuild these models over [start, end]
        # even if the snapshot looks unchanged - the right semantics for per-period
        # loads that just received fresh raw_* data.
        logger.info("ctx.plan: restate %s for period=%s", _PER_PERIOD_MARTS, period)
        ctx.plan(
            restate_models=list(_PER_PERIOD_MARTS),
            no_prompts=True,
            auto_apply=True,
            start=_period_to_date(period),
            end=_period_to_date(period),
        )

        # 3b. Plan + apply fact_revenue_adjusted - one restate per affected period.
        # SQLMesh's INCREMENTAL_BY_TIME_RANGE treats `end` as inclusive in days,
        # but with per-month period_start dates a multi-period restate easily
        # misses intervals.  Restating one period at a time keeps the contract
        # explicit and matches the per-period rebuild semantics from Phase 3.
        for p in affected:
            p_ds = _period_to_date(p)
            logger.info(
                "ctx.plan: restate %s for period=%s (start=end=%s)",
                _ADJUSTED_MART, p, p_ds,
            )
            ctx.plan(
                restate_models=[_ADJUSTED_MART],
                no_prompts=True,
                auto_apply=True,
                start=p_ds,
                end=p_ds,
            )

        # 3c. Validation marts (Phase 9): restate for the current @period only.
        # These are INCREMENTAL_BY_TIME_RANGE keyed by period_start and read raw_*
        # tables registered above, which only carry the current load's rows.  We
        # do not restate prior periods because raw_* is not back-filled.
        period_ds = _period_to_date(period)
        logger.info(
            "ctx.plan: restate validation marts %s for period=%s",
            list(_VALIDATION_MARTS), period,
        )
        ctx.plan(
            restate_models=list(_VALIDATION_MARTS),
            no_prompts=True,
            auto_apply=True,
            start=period_ds,
            end=period_ds,
        )
    finally:
        # Release SQLMesh's connection to the warehouse so the row-count audit
        # block below — and any subsequent read-only UI reads — do not collide.
        # DuckDB disallows mixing read_only/read_write on the same DB file when
        # there are existing connections with a different configuration.
        try:
            ctx.close()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 4. Row-count audit + audit_run + control_period
    # ------------------------------------------------------------------
    with warehouse.connect() as conn:
        for tbl in ("fact_revenue", "fact_backlog", "fact_gl"):
            n = conn.execute(
                f"SELECT COUNT(*) FROM main.{tbl} WHERE report_period = ?", [period]
            ).fetchone()[0]
            result.rows_inserted[tbl] = int(n)

        # adjusted: report per-period counts
        for p in affected:
            n = conn.execute(
                "SELECT COUNT(*) FROM main.fact_revenue_adjusted WHERE report_period = ?", [p]
            ).fetchone()[0]
            result.rows_inserted[f"fact_revenue_adjusted[{p}]"] = int(n)

        # control_period UPSERT (DRAFT unless already FINAL)
        existing = conn.execute(
            "SELECT status FROM control_period WHERE report_period = ?", [period]
        ).fetchone()
        current_status = existing[0] if existing else "EMPTY"
        new_status = current_status if current_status == "FINAL" else "DRAFT"

        ctrl_rev = conn.execute(
            "SELECT COALESCE(SUM(ext_inv_val), 0) FROM main.fact_revenue WHERE report_period = ?",
            [period],
        ).fetchone()[0]
        ctrl_gl = conn.execute(
            "SELECT COALESCE(SUM(COALESCE(debit, 0) - COALESCE(credit, 0)), 0) "
            "FROM main.fact_gl WHERE report_period = ?",
            [period],
        ).fetchone()[0]

        now = datetime.now()
        if existing:
            conn.execute(
                """
                UPDATE control_period
                   SET status = ?, last_load_run_id = ?,
                       control_total_revenue = ?, control_total_gl = ?,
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

        mapping_sha_json = json.dumps(result.sha256_inputs, sort_keys=True)
        total_inserted = sum(v for k, v in result.rows_inserted.items() if isinstance(v, int))
        conn.execute(
            """
            INSERT INTO audit_run
              (run_id, report_period, run_type, started_at, ended_at,
               rows_deleted, rows_inserted, sha256_inputs_json, notes)
            VALUES (?, ?, 'load', ?, CURRENT_TIMESTAMP, ?, ?, ?, ?)
            """,
            [
                run_id, period, started_at,
                0, total_inserted, mapping_sha_json,
                f"affected_periods={affected}",
            ],
        )

        # One audit_run per adjusted period, chained to the load run.
        for p in affected:
            n = result.rows_inserted.get(f"fact_revenue_adjusted[{p}]", 0)
            adj_run_id = str(uuid.uuid4())
            conn.execute(
                """
                INSERT INTO audit_run
                  (run_id, report_period, run_type, started_at, ended_at,
                   rows_deleted, rows_inserted, triggered_by_run_id, notes)
                VALUES (?, ?, 'adjusted_rebuild', ?, CURRENT_TIMESTAMP, ?, ?, ?, ?)
                """,
                [
                    adj_run_id, p, started_at, 0, int(n), run_id,
                    f"sqlmesh fact_revenue_adjusted period={p}",
                ],
            )

    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m src.run_sqlmesh")
    parser.add_argument("period", help="YYYY-MM")
    parser.add_argument("--config", default="config/settings.xlsx")
    parser.add_argument("--no-update-mappings", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=args.log_level,
        format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
    )

    cfg = load_config(args.config, report_month=args.period)
    result = run_sqlmesh_transform(
        args.period, cfg,
        update_mappings=not args.no_update_mappings,
        dry_run=args.dry_run,
    )

    print(f"\nrun_sqlmesh_transform {args.period} - run_id={result.run_id}")
    print("rows_inserted:")
    for tbl, n in result.rows_inserted.items():
        print(f"  {tbl:<40s} {n:>10}")
    print(f"affected_periods: {result.affected_periods}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
