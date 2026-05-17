"""
fact_revenue_adjusted rebuild — Phase 3 of the database-transformation initiative.

Background
----------
`fact_revenue_adjusted` is a CONCRETE table (user explicitly rejected the view
approach — see [[database-transformation]] § "Miss-ship rule").  It mirrors
`fact_revenue` plus three misship bookkeeping columns:

    original_inv_yyyymm     VARCHAR   — QAD source month (always preserved)
    misship_flag            INTEGER   — 1 for deferred-in rows, 0 otherwise
    misship_source_period   VARCHAR   — origin_period for deferred-in rows

Plus two provenance columns: `rebuild_run_id`, `rebuilt_at`.

Rebuild scope
-------------
The rebuild is driven by `fact_misship_ledger` rows.  For target report_period
X, the adjusted table contains:

  (a) Rows from fact_revenue with report_period=X whose invoice is NOT marked
      as deferred-OUT of X (i.e., no ledger row with origin_period=X and
      deferred_to_period<>X matches on (invoice_number, domain)).

  (b) Rows from fact_revenue with report_period=Y (Y != X) whose invoice IS
      marked as deferred-IN to X (ledger row with origin_period=Y and
      deferred_to_period=X matches).  These rows are rewritten with
      report_period=X, misship_flag=1, misship_source_period=Y.  The
      inv_yyyymm column is rewritten to the X period's YYYYMM form so the
      column always reflects the effective reporting month; the source month
      is preserved in original_inv_yyyymm.

Ledger join key: (UPPER(invoice_number), domain) — NULL domain on the ledger
matches every domain for that invoice (used when invoice numbers are globally
unique).  This mirrors the legacy SQLMesh mart_sqldb join logic from
HEAD~2 (commit df84e46).

Ledger duplicate handling: if the ledger has duplicate rows for the same
invoice (same origin/deferred_to/domain), the deferred-in join will fan out
each revenue line by the dupe count.  This matches the legacy SQLMesh
behaviour and is a data-quality concern of the ledger, not this module.
The 'kept' CTE uses NOT EXISTS so it is unaffected by ledger duplicates.

Rebuild may be performed on FINAL periods — adjusted is derived; only the
immutable source facts require the write guard.  `assert_writable` is NOT
called here.

Public API
----------
    rebuild_adjusted(conn, periods, triggered_by_run_id=None) -> dict

CLI
---
    python -m src.adjusted rebuild <period> [<period> ...]
"""
from __future__ import annotations

import argparse
import logging
import sys
import uuid
from datetime import datetime
from typing import Iterable

from src import warehouse

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Column projection
# ---------------------------------------------------------------------------
# All fact_revenue columns EXCEPT the partition key (report_period) and the
# inv_yyyymm column — we re-derive both for the adjusted projection.
#
# This list is derived from the warehouse schema (see
# warehouse._FACT_REVENUE_COLUMNS) and must stay in sync with it.
_FACT_REVENUE_PASSTHROUGH: tuple[str, ...] = (
    "inv_date",
    "ord_yyyymm",
    "ord_date",
    "end_cust",
    "bill_to",
    "name",
    "cust_type",
    "order_icoe",
    "sales_order",
    "icoe",
    "customer_po",
    "ord_type",
    "invoice_number",
    "pc",
    "pg",
    "item_group",
    "item_number",
    "pn_nohyphen",
    "customer_item",
    "qty_invoiced",
    "ext_inv_val",
    "ship_to",
    "ship_to_cust",
    "ship_to_country",
    "ship_to_city",
    "so_price",
    "cost",
    "ext_gm",
    "ext_inv_val_original_currency",
    "price_original_currency",
    "std_cost_original_currency",
    "ext_gm_original_currency",
    "description",
    "site",
    "emt_supplier",
    "emt_supplier2",
    "emt_type",
    "user_id",
    "item_added",
    "design_group",
    "remarks",
    "exch_rates",
    "domain",
    "currency_original",
    "consol_sm_usd",
    "dm_usd",
    "dl",
    "burden",
    "landing",
    "consol_cost",
    "calc_consol_cost",
    "calc_sm",
    "diff_cost",
    "tor_total",
    "date_booked",
    "source",
    "oem_re",
    "billto_cust_name_re",
    "channel",
    "country_re",
    "wh_re",
    "prod_series_re",
    "item_cost_match_status",
    "country_mapping_status",
    "oem_mapping_status",
    "item_cost_fx_rate",
    "item_cost_fx_rate_status",
    "item_cost_total_usd_unit",
    "load_run_id",
    "loaded_at",
)


# ---------------------------------------------------------------------------
# SQL templates
# ---------------------------------------------------------------------------

def _period_to_yyyymm(period: str) -> str:
    """Convert 'YYYY-MM' to 'YYYYMM' string (matches fact_revenue.inv_yyyymm)."""
    return period.replace("-", "")


def _build_insert_sql(target_period: str) -> str:
    """
    Build the INSERT … SELECT statement that populates one period's adjusted rows.

    Parameters are bound positionally — see _bind_params() for the order.
    """
    passthrough_csv = ", ".join(_FACT_REVENUE_PASSTHROUGH)
    select_passthrough_r = ", ".join(f"r.{c}" for c in _FACT_REVENUE_PASSTHROUGH)

    # ------------------------------------------------------------------
    # Kept rows: report_period=X AND no ledger row says invoice was
    # deferred OUT of X to some other period.
    #
    # A row "leaves X" when the ledger has origin_period=X and
    # deferred_to_period<>X for that invoice.
    # ------------------------------------------------------------------
    kept_cte = f"""
    kept AS (
      SELECT
        ? AS report_period,
        '{_period_to_yyyymm(target_period)}' AS inv_yyyymm,
        {select_passthrough_r},
        r.inv_yyyymm AS original_inv_yyyymm,
        0           AS misship_flag,
        CAST(NULL AS VARCHAR) AS misship_source_period,
        ? AS rebuild_run_id,
        CURRENT_TIMESTAMP AS rebuilt_at
      FROM fact_revenue r
      WHERE r.report_period = ?
        AND NOT EXISTS (
          SELECT 1
          FROM fact_misship_ledger l
          WHERE l.origin_period = ?
            AND l.deferred_to_period <> ?
            AND UPPER(TRIM(CAST(r.invoice_number AS VARCHAR))) = l.invoice_number
            AND (l.domain IS NULL
                 OR l.domain = UPPER(TRIM(CAST(r.domain AS VARCHAR))))
        )
    )
    """

    # ------------------------------------------------------------------
    # Deferred-in rows: invoice originally lived in some Y!=X, ledger says
    # it was deferred INTO X.  We pull these rows from fact_revenue
    # (report_period=Y) and rewrite them with report_period=X.
    # ------------------------------------------------------------------
    deferred_in_cte = f"""
    deferred_in AS (
      SELECT
        ? AS report_period,
        '{_period_to_yyyymm(target_period)}' AS inv_yyyymm,
        {select_passthrough_r},
        r.inv_yyyymm AS original_inv_yyyymm,
        1           AS misship_flag,
        l.origin_period AS misship_source_period,
        ? AS rebuild_run_id,
        CURRENT_TIMESTAMP AS rebuilt_at
      FROM fact_revenue r
      JOIN fact_misship_ledger l
        ON UPPER(TRIM(CAST(r.invoice_number AS VARCHAR))) = l.invoice_number
       AND (l.domain IS NULL
            OR l.domain = UPPER(TRIM(CAST(r.domain AS VARCHAR))))
      WHERE l.deferred_to_period = ?
        AND l.origin_period <> ?
        AND r.report_period = l.origin_period
    )
    """

    insert_cols = (
        ["report_period", "inv_yyyymm"]
        + list(_FACT_REVENUE_PASSTHROUGH)
        + [
            "original_inv_yyyymm",
            "misship_flag",
            "misship_source_period",
            "rebuild_run_id",
            "rebuilt_at",
        ]
    )
    cols_csv = ", ".join(insert_cols)

    return f"""
    INSERT INTO fact_revenue_adjusted ({cols_csv})
    WITH {kept_cte},
    {deferred_in_cte}
    SELECT * FROM kept
    UNION ALL
    SELECT * FROM deferred_in
    """


def _bind_params(target_period: str, rebuild_run_id: str) -> list:
    """Positional parameters for the SQL produced by _build_insert_sql()."""
    return [
        # kept CTE
        target_period,         # ? AS report_period
        rebuild_run_id,        # ? AS rebuild_run_id
        target_period,         # WHERE r.report_period = ?
        target_period,         # l.origin_period = ?
        target_period,         # l.deferred_to_period <> ?
        # deferred_in CTE
        target_period,         # ? AS report_period
        rebuild_run_id,        # ? AS rebuild_run_id
        target_period,         # WHERE l.deferred_to_period = ?
        target_period,         # AND l.origin_period <> ?
    ]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def rebuild_adjusted(
    conn,
    periods: Iterable[str],
    triggered_by_run_id: str | None = None,
) -> dict[str, dict[str, int]]:
    """
    Rebuild `fact_revenue_adjusted` for each period in `periods`.

    For each period:
      1. BEGIN TRANSACTION
      2. Count existing rows: SELECT COUNT(*) FROM fact_revenue_adjusted
         WHERE report_period = ?
      3. DELETE FROM fact_revenue_adjusted WHERE report_period = ?
      4. INSERT new rows (UNION ALL of kept + deferred-in projection).
      5. INSERT audit_run row with run_type='adjusted_rebuild'.
      6. COMMIT.

    Allowed on FINAL periods — adjusted is derived.  Only `fact_revenue`
    writes are gated by `control_period.status`, and `assert_writable` is
    intentionally NOT called here.

    Args:
        conn: open DuckDB connection (warehouse).
        periods: iterable of 'YYYY-MM' strings.  Duplicates are de-duped.
        triggered_by_run_id: optional run_id of the load that triggered this
            rebuild — propagated to audit_run.triggered_by_run_id.

    Returns:
        Mapping {period: {'deleted': n, 'inserted': n}}.
    """
    # De-dupe while preserving the caller's iteration order
    seen: set[str] = set()
    ordered_periods: list[str] = []
    for p in periods:
        if p and p not in seen:
            seen.add(p)
            ordered_periods.append(p)

    if not ordered_periods:
        return {}

    results: dict[str, dict[str, int]] = {}

    for period in ordered_periods:
        rebuild_run_id = str(uuid.uuid4())
        started_at = datetime.now()
        logger.info(
            "rebuild_adjusted: period=%s rebuild_run_id=%s triggered_by=%s",
            period, rebuild_run_id, triggered_by_run_id,
        )

        conn.execute("BEGIN TRANSACTION")
        try:
            deleted_count = conn.execute(
                "SELECT COUNT(*) FROM fact_revenue_adjusted WHERE report_period = ?",
                [period],
            ).fetchone()[0]

            conn.execute(
                "DELETE FROM fact_revenue_adjusted WHERE report_period = ?",
                [period],
            )

            insert_sql = _build_insert_sql(period)
            params = _bind_params(period, rebuild_run_id)
            conn.execute(insert_sql, params)

            inserted_count = conn.execute(
                "SELECT COUNT(*) FROM fact_revenue_adjusted WHERE report_period = ?",
                [period],
            ).fetchone()[0]

            conn.execute(
                """
                INSERT INTO audit_run
                  (run_id, report_period, run_type, started_at, ended_at,
                   rows_deleted, rows_inserted, triggered_by_run_id, notes)
                VALUES (?, ?, 'adjusted_rebuild', ?, CURRENT_TIMESTAMP, ?, ?, ?, ?)
                """,
                [
                    rebuild_run_id,
                    period,
                    started_at,
                    int(deleted_count),
                    int(inserted_count),
                    triggered_by_run_id,
                    f"rebuild_adjusted period={period}",
                ],
            )

            conn.execute("COMMIT")
            results[period] = {"deleted": int(deleted_count), "inserted": int(inserted_count)}
            logger.info(
                "rebuild_adjusted: %s deleted=%d inserted=%d",
                period, deleted_count, inserted_count,
            )
        except Exception:
            conn.execute("ROLLBACK")
            logger.exception("rebuild_adjusted: rollback for period=%s", period)
            raise

    return results


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m src.adjusted")
    sub = parser.add_subparsers(dest="command", required=True)

    p_rebuild = sub.add_parser(
        "rebuild",
        help="Rebuild fact_revenue_adjusted for one or more periods.",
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
