-- Validation model: validation_excluded_bill_to_revenue
--
-- Captures all raw revenue rows that are removed by the Bill To exclusion
-- (i.e. rows present in stg_revenue_qad_all_domains_raw but absent from
-- stg_revenue due to a match in map_bill_to_exclude).
--
-- Purpose: audit trail and debugging. Exported to
--   data/validation/YYYY/MM/excluded_bill_to_revenue.csv
-- by run_sqlmesh.py after every pipeline run.
--
-- Rows in this table are expected when BillToExclude.xlsx is populated.
-- An empty table means no revenue was excluded (normal when the file is empty).

MODEL (
  name reporting_automation.validation_excluded_bill_to_revenue,
  kind FULL,
  dialect duckdb,
  description 'Revenue rows excluded by BillToExclude — audit trail for pipeline review'
);

SELECT
  r.inv_yyyymm                                     AS inv_yyyymm,
  r.sales_order                                    AS sales_order,
  r.invoice_number                                 AS invoice_number,
  r.bill_to                                        AS bill_to,
  r.customer_name                                  AS customer_name,
  TRY_CAST(r.ext_inv_val_usd AS DOUBLE)            AS ext_inv_val_usd,
  r.domain                                         AS source,
  r.source_file                                    AS source_file,
  excl.domain                                      AS exclude_rule_domain
FROM reporting_automation.stg_revenue_qad_all_domains_raw r
INNER JOIN reporting_automation.map_bill_to_exclude excl
  ON  excl.bill_to_exclude = UPPER(TRIM(CAST(r.bill_to AS VARCHAR)))
  AND (
    excl.domain = ''
    OR excl.domain = UPPER(TRIM(CAST(r.domain AS VARCHAR)))
  )
ORDER BY
  TRY_CAST(r.ext_inv_val_usd AS DOUBLE) DESC NULLS LAST,
  r.inv_yyyymm,
  r.bill_to
