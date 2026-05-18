"""SQLMesh macros for the warehouse-backed reporting-automation pipeline.

All input sources now live inside the same warehouse DuckDB:
  - `raw_revenue`, `raw_backlog`, `raw_gl`, `raw_misship`, `raw_item_cost`
    are tables registered by src/run_sqlmesh.py before each plan() invocation.
    Every row carries `report_period` (VARCHAR 'YYYY-MM').
  - `dim_*_mapping` tables hold SCD-2 mapping history.

The old parquet+macro indirection is gone (no more @prepared_path /
@misship_ledger_select / @ytd_prior_months_union).  Models reference the
SQLMesh `@period` / `@period_yyyymm` / `@period_start` / `@ytd_start`
variables that src/run_sqlmesh.py overrides per plan() call.

Phase 9 restored four small helper macros so that the per-row Customer-CON
marts and the YTD models can express month arithmetic against the @period
variable without each model re-implementing it:

  @report_yyyymm()      -> INTEGER YYYYMM derived from @period
  @prior_yyyymm(n)      -> INTEGER YYYYMM for n months before @period
  @ytd_start_yyyymm()   -> INTEGER YYYYMM (January of @period's year, or
                            override via the YTD_START_YYYYMM variable)

These read the same `period` variable that the marts use directly; no new
configuration is required.  Year boundaries are handled correctly.
"""
from __future__ import annotations

from sqlglot import exp
from sqlmesh import macro


def _period_parts(evaluator) -> tuple[int, int]:
    """Return (year, month) from the @period variable (default 2026-04)."""
    period = str(evaluator.var("period", "2026-04"))
    year, month = period.split("-")
    return int(year), int(month)


@macro()
def report_yyyymm(evaluator) -> exp.Literal:
    """Return @period as an INTEGER YYYYMM literal (e.g. 202604)."""
    year, month = _period_parts(evaluator)
    return exp.Literal.number(year * 100 + month)


@macro()
def prior_yyyymm(evaluator, n: exp.Literal) -> exp.Literal:
    """Return INTEGER YYYYMM for `n` months before @period.

    Handles year boundaries correctly (e.g. 202601 - 1 month -> 202512).
    `n` must be a positive integer literal.
    """
    year, month = _period_parts(evaluator)
    offset = int(n.name)
    total_months = year * 12 + (month - 1) - offset
    result_year = total_months // 12
    result_month = total_months % 12 + 1
    return exp.Literal.number(result_year * 100 + result_month)


@macro()
def ytd_start_yyyymm(evaluator) -> exp.Literal:
    """Return YTD start as INTEGER YYYYMM.

    Honours the optional YTD_START_YYYYMM variable; otherwise defaults to
    January of @period's year.
    """
    val = evaluator.var("YTD_START_YYYYMM", None)
    if val is not None:
        return exp.Literal.number(int(str(val)))
    year, _ = _period_parts(evaluator)
    return exp.Literal.number(year * 100 + 1)
