"""
Report runner — refresh_one / refresh_all.

Flow for :func:`refresh_one`:
  1. registry.get_by_id(report_id) -> Report instance.
  2. Validate params.
  3. Compute model SHA + cache path.
  4. If not force and cache hit:
       - load xlsx bytes from cache.
       - re-query preview_df live for the UI.
  5. Else: invoke SQLMesh ``ctx.plan(restate_models=[...])`` for the report's
     model + period range, then run report.query + report.format_excel and
     write cache.
  6. Write audit_run row run_type='report_refresh'.

Flow for :func:`refresh_all`:
  1. Collect every distinct sqlmesh_model across the registry.
  2. SINGLE ctx.plan(restate_models=[...]) covering all of them at the
     selected period — this is the optimisation over calling refresh_one in a
     loop.
  3. For each registered report, call refresh_one with force=False so the
     freshly-built cache hit on the same plan run.
  4. Write parent audit_run row run_type='report_refresh_all'.
"""
from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import polars as pl

from src import warehouse
from src.reports import cache as report_cache
from src.reports.base import Report
from src.reports.registry import registry

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Result container
# ---------------------------------------------------------------------------

@dataclass
class RefreshResult:
    report_id: str
    period: str | None = None
    run_id: str = ""
    cache_hit: bool = False
    bytes: bytes | None = None
    preview_df: pl.DataFrame | None = None
    error: str | None = None
    duration_ms: int = 0
    audit_run_id: str | None = None
    rows: int = 0


# ---------------------------------------------------------------------------
# SQLMesh helpers
# ---------------------------------------------------------------------------

def _period_to_date(period: str) -> str:
    return f"{period}-01"


def _build_sm_context(period: str):
    """Construct a SQLMesh Context targeting the warehouse DuckDB.

    Mirrors ``src.run_sqlmesh`` so report models live alongside the existing
    marts.  We rebuild the Context per call — SQLMesh maintains state in the
    sqlmesh_state.duckdb file.
    """
    # Mirror the import quirks from src.run_sqlmesh.
    import sys
    import types

    _magics_stub = types.ModuleType("sqlmesh.magics")
    _magics_stub.__file__ = "<stub>"
    sys.modules.setdefault("sqlmesh.magics", _magics_stub)

    import ast as _ast
    if not hasattr(_ast, "Str"):
        _ast.Str = _ast.Constant  # type: ignore[attr-defined]

    import sqlmesh
    from sqlmesh.core.config import (
        Config as SMConfig,
        DuckDBConnectionConfig,
        GatewayConfig,
        ModelDefaultsConfig,
    )

    from src.run_sqlmesh import (
        SQLMESH_PROJECT_DIR,
        SQLMESH_STATE_DUCKDB,
        WAREHOUSE_DUCKDB,
        _ytd_start_for,
    )

    gateway = GatewayConfig(
        connection=DuckDBConnectionConfig(database=str(WAREHOUSE_DUCKDB)),
        state_connection=DuckDBConnectionConfig(database=str(SQLMESH_STATE_DUCKDB)),
    )
    sm_config = SMConfig(
        project="reporting_automation",
        gateways={"default": gateway},
        default_gateway="default",
        model_defaults=ModelDefaultsConfig(dialect="duckdb"),
        variables={
            "period":        period,
            "period_yyyymm": int(period.replace("-", "")),
            "period_start":  _period_to_date(period),
            "ytd_start":     _ytd_start_for(period),
        },
    )
    return sqlmesh.Context(paths=str(SQLMESH_PROJECT_DIR), config=sm_config)


def _restate_models(period: str, models: list[str]) -> None:
    """Single ctx.plan() that restates the given models for `period`.

    All-or-nothing semantics: SQLMesh re-derives the listed models against
    the current raw_* tables in the warehouse.  Per the design, raw_* is
    only populated by a recent ``python -m src.load`` — so reports rebuild
    on top of whichever fact_* snapshot is currently in the warehouse.

    If the requested models aren't promoted to prod yet (Phase 12 first
    boot, or any time a brand-new report model is added), a bootstrap
    ctx.plan() registers them before the restate call.
    """
    ctx = _build_sm_context(period)

    # Bootstrap: if any requested model is missing from the prod environment,
    # run an initial ctx.plan() to register every model.  This is the same
    # defensive pattern used by src.run_sqlmesh.
    try:
        prod_env = ctx.state_sync.get_environment("prod")
    except Exception:
        prod_env = None
    needs_bootstrap = prod_env is None
    if prod_env is not None:
        prod_names = {s.name for s in prod_env.snapshots}
        # Snapshot names are quoted FQNs like '"warehouse"."main"."foo"'.
        # We match by suffix on the model short name.
        for m in models:
            short = m.split(".")[-1]
            if not any(short in n for n in prod_names):
                needs_bootstrap = True
                break
    # Always run a no-restate plan() first.  This is cheap when nothing has
    # changed (SQLMesh returns immediately) and necessary when:
    #   * report models were just added (first-time registration), or
    #   * a model's SQL was edited (SQLMesh detects breaking changes and
    #     promotes the new snapshot to prod so subsequent reads pick it up).
    # Without this, `restate_models` against an unchanged-snapshot env will
    # not propagate VIEW redefinitions, since views aren't time-windowed.
    if needs_bootstrap:
        logger.info("ctx.plan: bootstrap pass to register new report models")
    else:
        logger.info("ctx.plan: no-restate pass to pick up model edits")
    ctx.plan(no_prompts=True, auto_apply=True)

    ds = _period_to_date(period)
    logger.info("ctx.plan: restate %s for period=%s", models, period)
    ctx.plan(
        restate_models=list(models),
        no_prompts=True,
        auto_apply=True,
        start=ds,
        end=ds,
    )
    # Release SQLMesh's connection to the warehouse so subsequent
    # warehouse.connect(read_only=True) calls don't collide.  DuckDB
    # disallows mixing read_only/read_write on the same DB file.
    try:
        ctx.close()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Audit helpers
# ---------------------------------------------------------------------------

def _audit_insert(period: str, run_type: str, *, notes: str,
                  triggered_by: str | None = None) -> str:
    """INSERT one audit_run row and return its run_id."""
    run_id = str(uuid.uuid4())
    with warehouse.connect() as conn:
        warehouse.init_schema(conn)
        conn.execute(
            """
            INSERT INTO audit_run
              (run_id, report_period, run_type, started_at, ended_at,
               rows_deleted, rows_inserted, triggered_by_run_id, notes)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP, 0, 0, ?, ?)
            """,
            [run_id, period, run_type, datetime.now(), triggered_by, notes],
        )
    return run_id


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def refresh_one(
    report_id: str,
    params: dict[str, Any],
    config,
    *,
    force: bool = False,
    triggered_by: str | None = None,
    skip_sqlmesh: bool = False,
) -> RefreshResult:
    """Refresh a single report.

    Args:
        report_id:     Registered report id.
        params:        Parameter dict.  Will be validated against
                       ``report.parameters``.
        config:        PipelineConfig (unused for now but reserved).
        force:         When True, ignore cache and rebuild via SQLMesh.
        triggered_by:  Parent audit run_id (used by refresh_all to chain).
        skip_sqlmesh:  When True, skip the ctx.plan() step (used by
                       refresh_all which already restated the model set).

    Returns: :class:`RefreshResult`.
    """
    t0 = time.monotonic()
    result = RefreshResult(report_id=report_id, run_id=str(uuid.uuid4()))
    try:
        report = registry.get_by_id(report_id)
        validated = report.validate_params(params)
        period = validated.get(report.period_param)
        result.period = period

        model_sha = report_cache.model_sha_for(report.sqlmesh_model)
        cached = (
            None if force
            else report_cache.read(report_id, validated, model_sha)
        )

        if cached is not None:
            result.cache_hit = True
            result.bytes = cached
            # Live preview even on cache hit — the cache only stores bytes.
            with warehouse.connect(read_only=True) as conn:
                df = report.query(conn, validated)
            result.preview_df = df.head(100) if df is not None else None
            result.rows = df.height if df is not None else 0
        else:
            # Cache miss → restate the model and rebuild.
            if not skip_sqlmesh:
                _restate_models(period, [report.sqlmesh_model])

            with warehouse.connect(read_only=True) as conn:
                df = report.query(conn, validated)

            xlsx = report.format_excel(df, validated)
            report_cache.write(report_id, validated, model_sha, xlsx)
            result.bytes = xlsx
            result.preview_df = df.head(100) if df is not None else None
            result.rows = df.height if df is not None else 0

        result.duration_ms = int((time.monotonic() - t0) * 1000)
        notes = (
            f"report_id={report_id}; cache_hit={result.cache_hit}; "
            f"rows={result.rows}; duration_ms={result.duration_ms}"
        )
        result.audit_run_id = _audit_insert(
            period or "0000-00", "report_refresh",
            notes=notes, triggered_by=triggered_by,
        )
        return result
    except Exception as exc:
        logger.exception("refresh_one failed for %s", report_id)
        result.error = str(exc)
        result.duration_ms = int((time.monotonic() - t0) * 1000)
        return result


def refresh_all(
    period: str,
    config,
    *,
    force: bool = False,
) -> dict[str, RefreshResult]:
    """Refresh every registered report for `period`.

    Optimisation: a single ctx.plan() restates EVERY distinct sqlmesh_model
    in one shot.  Individual reports then read from the freshly-built tables
    and write xlsx caches.  This is the contract the design promises.
    """
    t0 = time.monotonic()
    all_reports = registry.get_all()
    distinct_models = sorted({r.sqlmesh_model for r in all_reports
                              if r.sqlmesh_model})

    parent_run_id = str(uuid.uuid4())
    logger.info(
        "refresh_all period=%s reports=%d models=%d",
        period, len(all_reports), len(distinct_models),
    )

    # 1. Single ctx.plan covering every distinct model.
    if distinct_models and not force:
        # When force=False we always restate — the user clicked Refresh All.
        _restate_models(period, distinct_models)
    elif distinct_models and force:
        _restate_models(period, distinct_models)

    # 2. Per-report refresh (cache may now hit on the freshly built tables;
    #    we pass skip_sqlmesh=True to avoid a second plan() per report).
    results: dict[str, RefreshResult] = {}
    for report in all_reports:
        # Bake the period into params dict if the report uses 'period'.
        params = {report.period_param: period}
        # Fill defaults from declared parameters.
        for p in report.parameters:
            if p.name not in params and p.default is not None:
                params[p.name] = p.default

        # Clear cache for the param-set since model just changed.
        if force:
            report_cache.clear_for_report(report.id)

        # We just rebuilt the model — bypass the per-report SQLMesh call so
        # we don't pay the cost N times.  But also clear stale cache so we
        # actually pick up the rebuild.
        if not force:
            # Clear the entry for these params so we regenerate xlsx bytes.
            model_sha = report_cache.model_sha_for(report.sqlmesh_model)
            p = report_cache.cache_path(report.id, params, model_sha)
            if p.exists():
                try:
                    p.unlink()
                except Exception:
                    pass

        r = refresh_one(
            report.id, params, config,
            force=False,
            triggered_by=parent_run_id,
            skip_sqlmesh=True,
        )
        results[report.id] = r

    duration_ms = int((time.monotonic() - t0) * 1000)
    notes = (
        f"reports={len(all_reports)}; models={len(distinct_models)}; "
        f"duration_ms={duration_ms}; force={force}"
    )
    # Write parent audit row with the pre-allocated parent_run_id.
    with warehouse.connect() as conn:
        warehouse.init_schema(conn)
        conn.execute(
            """
            INSERT INTO audit_run
              (run_id, report_period, run_type, started_at, ended_at,
               rows_deleted, rows_inserted, notes)
            VALUES (?, ?, 'report_refresh_all', ?, CURRENT_TIMESTAMP, 0, 0, ?)
            """,
            [parent_run_id, period, datetime.now(), notes],
        )

    return results
