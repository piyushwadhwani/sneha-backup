-- Validation model: validation_excluded_bill_to_revenue
--
-- Captures all raw revenue rows that are removed by the Bill To exclusion —
-- i.e. rows present in the raw QAD revenue load that match an entry in
-- map_bill_to_exclude and therefore never appear in fact_revenue.
--
-- Phase 9 adaptation:
--   * Original read reporting_automation.stg_revenue_qad_all_domains_raw
--     (the per-month merged parquet).  New source is main.raw_revenue, the
--     in-warehouse table registered by src/run_sqlmesh.py from the
--     prepare_data.prepare()['revenue'] DataFrame.  raw_revenue carries
--     report_period and the original (snake_cased) QAD columns including
--     ext_inv_val_usd and source_file.
--   * map_bill_to_exclude is the SCD-filtered staging model (Phase 8).
--   * Kind is INCREMENTAL_BY_TIME_RANGE on period_start so the orchestrator
--     can restate it on the current @period without disturbing prior loads.
--     The output is keyed by report_period so Page 5 (Validation) can read
--     it per the selected period.

MODEL (
  name main.validation_excluded_bill_to_revenue,
  kind INCREMENTAL_BY_TIME_RANGE (
    time_column period_start
  ),
  dialect duckdb,
  description 'Revenue rows excluded by BillToExclude — audit trail for pipeline review'
);

SELECT
  r.report_period,
  CAST(r.report_period || '-01' AS DATE)            AS period_start,
  TRY_CAST(r.inv_yyyymm AS INTEGER)                 AS inv_yyyymm,
  r.sales_order                                     AS sales_order,
  r.invoice_number                                  AS invoice_number,
  r.bill_to                                         AS bill_to,
  r.customer_name                                   AS customer_name,
  TRY_CAST(r.ext_inv_val_usd AS DOUBLE)             AS ext_inv_val_usd,
  r.domain                                          AS source,
  r.source_file                                     AS source_file,
  excl.domain                                       AS exclude_rule_domain
FROM main.raw_revenue r
INNER JOIN main.map_bill_to_exclude excl
  ON  excl.bill_to_exclude = UPPER(TRIM(CAST(r.bill_to AS VARCHAR)))
  AND (
    excl.domain = ''
    OR excl.domain = UPPER(TRIM(CAST(r.domain AS VARCHAR)))
  )
WHERE CAST(r.report_period || '-01' AS DATE) BETWEEN @start_ds AND @end_ds
ORDER BY
  TRY_CAST(r.ext_inv_val_usd AS DOUBLE) DESC NULLS LAST,
  r.inv_yyyymm,
  r.bill_to
