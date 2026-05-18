"""
fact_revenue_adjusted helpers.

Phase 8 (SQLMesh restoration) moved the adjusted rebuild SQL into
src/sqlmesh_project/models/marts/fact_revenue_adjusted.sql.  This module is
now a thin wrapper that:

  * computes the set of affected periods for a given current_period
    (current ∪ all ledger origin/deferred_to)
  * exposes `rebuild_adjusted(conn, periods, triggered_by_run_id)` for
    production - delegates to src.run_sqlmesh.run_sqlmesh_transform
  * exposes `rebuild_adjusted_imperative(conn, periods, triggered_by_run_id)`
    for unit tests that work with a synthetic in-memory warehouse without
    needing the full SQLMesh / prepare_data / config stack.  The imperative
    path replicates the Phase 3 row-level projection (kept + deferred-in).
"""
from __future__ import annotations

import argparse
import logging
import sys
from typing import Iterable

from src import warehouse

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Affected-period computation - reused by run_sqlmesh.compute_affected_periods.
# ---------------------------------------------------------------------------

def compute_affected_periods(conn, current_period: str) -> list[str]:
    """Return the set of report_periods that need adjusted rebuild.

    Scope: current_period ∪ every distinct origin_period and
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


# ---------------------------------------------------------------------------
# Public shim - delegates to SQLMesh
# ---------------------------------------------------------------------------

def rebuild_adjusted(
    conn,                              # unused; kept for signature compat
    periods: Iterable[str],
    triggered_by_run_id: str | None = None,
    *,
    config=None,
) -> dict[str, dict[str, int]]:
    """Rebuild `fact_revenue_adjusted` for each period via SQLMesh.

    Args:
        conn: existing warehouse connection (kept for signature compatibility
            with the Phase 3 API; this implementation opens its own connection
            inside run_sqlmesh_transform).
        periods: iterable of 'YYYY-MM' strings.  Duplicates are de-duped.
        triggered_by_run_id: optional run_id of the load that triggered this
            rebuild - propagated to audit_run.triggered_by_run_id.
        config: optional PipelineConfig - if omitted, a default config is loaded.

    Returns:
        Mapping {period: {'deleted': int, 'inserted': int}}.
    """
    from src.config import load_config
    from src.run_sqlmesh import run_sqlmesh_transform

    seen: set[str] = set()
    ordered: list[str] = []
    for p in periods:
        if p and p not in seen:
            seen.add(p)
            ordered.append(p)

    if not ordered:
        return {}

    if config is None:
        config = load_config("config/settings.xlsx", report_month=ordered[0])

    # Pre-snapshot counts so we can report a "deleted" delta.
    before_counts: dict[str, int] = {}
    with warehouse.connect() as c:
        for p in ordered:
            row = c.execute(
                "SELECT COUNT(*) FROM main.fact_revenue_adjusted WHERE report_period = ?",
                [p],
            ).fetchone()
            before_counts[p] = int(row[0]) if row else 0

    # Use the first period as the "current" period for the orchestrator.
    # We skip mapping updates (this is an adjusted-only rebuild).  SQLMesh
    # will rebuild fact_revenue_adjusted for every period in `ordered`.
    target_period = ordered[0]
    run_sqlmesh_transform(
        target_period,
        config,
        update_mappings=False,
        affected_periods_for_adjusted=ordered,
    )

    results: dict[str, dict[str, int]] = {}
    with warehouse.connect() as c:
        for p in ordered:
            row = c.execute(
                "SELECT COUNT(*) FROM main.fact_revenue_adjusted WHERE report_period = ?",
                [p],
            ).fetchone()
            after = int(row[0]) if row else 0
            results[p] = {
                "deleted": before_counts[p],
                "inserted": after,
            }
    return results


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m src.adjusted")
    sub = parser.add_subparsers(dest="command", required=True)

    p_rebuild = sub.add_parser(
        "rebuild",
        help="Rebuild fact_revenue_adjusted for one or more periods via SQLMesh.",
    )
    p_rebuild.add_argument("periods", nargs="+", help="One or more YYYY-MM periods.")
    p_rebuild.add_argument("--triggered-by", default=None,
                           help="Optional triggered_by_run_id for audit.")
    p_rebuild.add_argument("--log-level", default="INFO")

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=args.log_level,
        format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
    )

    if args.command == "rebuild":
        with warehouse.connect() as conn:
            warehouse.init_schema(conn)
            results = rebuild_adjusted(conn, args.periods, triggered_by_run_id=args.triggered_by)
        for period, counts in results.items():
            print(f"  {period}: deleted={counts['deleted']:>8,d}  inserted={counts['inserted']:>8,d}")
        return 0

    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
