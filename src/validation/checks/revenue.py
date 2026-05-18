"""Revenue-quality validation checks.

Drill source: `fact_revenue_adjusted` (post-misship). This is the table
the reports actually consume, so a missing mapping here is what ops sees
in the final numbers.
"""
from __future__ import annotations

from src.validation.framework import ValidationCheck


# --- Row-level integrity ---------------------------------------------------

_DUPLICATE_INVOICES_SQL = """
SELECT invoice_number,
       COUNT(*) AS row_count,
       SUM(ext_inv_val) AS ext_inv_val_total,
       MIN(bill_to) AS bill_to_sample,
       MIN(domain)  AS domain_sample
  FROM fact_revenue_adjusted
 WHERE report_period = ?
   AND invoice_number IS NOT NULL AND invoice_number <> ''
 GROUP BY invoice_number
HAVING COUNT(*) > 1
 ORDER BY row_count DESC
"""


_NULL_QTY_OR_VALUE_SQL = """
SELECT invoice_number, bill_to, item_number, domain,
       qty_invoiced, ext_inv_val, inv_yyyymm
  FROM fact_revenue_adjusted
 WHERE report_period = ?
   AND (qty_invoiced IS NULL OR ext_inv_val IS NULL)
"""


_MISSING_COUNTRY_SQL = """
SELECT invoice_number, bill_to, ship_to, ship_to_country,
       country_re, country_mapping_status,
       ext_inv_val
  FROM fact_revenue_adjusted
 WHERE report_period = ?
   AND (country_re IS NULL OR country_re = '')
"""


_MISSING_ITEM_COST_SQL = """
SELECT invoice_number, item_number, domain,
       qty_invoiced, ext_inv_val,
       item_cost_match_status, item_cost_total_usd_unit
  FROM fact_revenue_adjusted
 WHERE report_period = ?
   AND (item_cost_match_status IS NULL
        OR item_cost_match_status NOT IN ('OK','MATCHED'))
"""


CHECKS = [
    ValidationCheck(
        id="duplicate_invoices",
        label="Duplicate invoice numbers",
        failing_rows_sql=_DUPLICATE_INVOICES_SQL,
        classify=lambda n: "PASS" if n == 0 else "WARN",
        detail_template="{n:,} invoice numbers appear more than once",
        drill_columns=[
            "invoice_number", "row_count", "ext_inv_val_total",
            "bill_to_sample", "domain_sample",
        ],
    ),
    ValidationCheck(
        id="null_qty_or_value",
        label="Data integrity (null qty / value)",
        failing_rows_sql=_NULL_QTY_OR_VALUE_SQL,
        classify=lambda n: "PASS" if n == 0 else "WARN",
        detail_template="{n:,} revenue rows with NULL qty_invoiced or ext_inv_val",
        drill_columns=[
            "invoice_number", "bill_to", "item_number", "domain",
            "qty_invoiced", "ext_inv_val", "inv_yyyymm",
        ],
    ),
    ValidationCheck(
        id="missing_country",
        label="Country coverage",
        failing_rows_sql=_MISSING_COUNTRY_SQL,
        classify=lambda n: "PASS" if n == 0 else ("WARN" if n < 50 else "FAIL"),
        detail_template="{n:,} revenue rows lack country_re",
        drill_columns=[
            "invoice_number", "bill_to", "ship_to", "ship_to_country",
            "country_re", "country_mapping_status", "ext_inv_val",
        ],
    ),
    ValidationCheck(
        id="missing_item_cost",
        label="Item-cost coverage",
        failing_rows_sql=_MISSING_ITEM_COST_SQL,
        classify=lambda n: "PASS" if n == 0 else ("WARN" if n < 1000 else "FAIL"),
        detail_template="{n:,} revenue rows without item-cost match",
        drill_columns=[
            "invoice_number", "item_number", "domain",
            "qty_invoiced", "ext_inv_val",
            "item_cost_match_status", "item_cost_total_usd_unit",
        ],
    ),
]
