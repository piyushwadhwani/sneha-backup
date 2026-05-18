"""Misship-related validation checks.

By policy these checks drill from `fact_revenue` (pre-misship), not from
`fact_revenue_adjusted`: ops needs to see the raw QAD-sourced invoice rows
behind a flagged ledger entry, before any deferral logic moves them.
"""
from __future__ import annotations

from src.validation.framework import ValidationCheck


_MALFORMED_LEDGER_SQL = """
SELECT report_period,
       invoice_number,
       domain,
       original_inv_yyyymm,
       effective_inv_yyyymm,
       origin_period,
       deferred_to_period,
       reason,
       notes
  FROM fact_misship_ledger
 WHERE (origin_period = ? OR deferred_to_period = ?)
   AND (invoice_number IS NULL OR invoice_number = ''
        OR deferred_to_period IS NULL
        OR origin_period IS NULL)
"""


# Misship ledger rows whose invoice_number doesn't exist in fact_revenue for
# the origin period. These are the rows that will silently no-op the misship
# rebuild — almost always typos. Drill source: fact_revenue (pre-misship).
_ORPHAN_LEDGER_SQL = """
SELECT l.invoice_number,
       l.origin_period,
       l.deferred_to_period,
       l.domain,
       l.reason,
       l.notes
  FROM fact_misship_ledger l
  LEFT JOIN fact_revenue r
    ON r.invoice_number = l.invoice_number
   AND r.report_period  = l.origin_period
 WHERE (l.origin_period = ? OR l.deferred_to_period = ?)
   AND l.invoice_number IS NOT NULL AND l.invoice_number <> ''
   AND r.invoice_number IS NULL
"""


CHECKS = [
    ValidationCheck(
        id="misship_ledger_malformed",
        label="MissShip ledger — malformed rows",
        failing_rows_sql=_MALFORMED_LEDGER_SQL,
        params=lambda p: [p, p],
        classify=lambda n: "PASS" if n == 0 else "FAIL",
        detail_template="{n:,} malformed ledger rows touching this period",
        drill_columns=[
            "invoice_number", "domain", "original_inv_yyyymm",
            "effective_inv_yyyymm", "origin_period", "deferred_to_period",
            "reason", "notes",
        ],
    ),
    ValidationCheck(
        id="misship_ledger_orphan_invoice",
        label="MissShip ledger — invoice not in fact_revenue",
        failing_rows_sql=_ORPHAN_LEDGER_SQL,
        params=lambda p: [p, p],
        classify=lambda n: "PASS" if n == 0 else ("WARN" if n < 5 else "FAIL"),
        detail_template="{n:,} ledger rows reference invoices missing from fact_revenue",
        drill_columns=[
            "invoice_number", "origin_period", "deferred_to_period",
            "domain", "reason", "notes",
        ],
    ),
]
