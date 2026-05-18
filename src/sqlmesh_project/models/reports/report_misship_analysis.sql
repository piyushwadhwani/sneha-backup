-- Report model: report_misship_analysis
--
-- Phase 12 starter report.  Combines fact_revenue_adjusted with
-- fact_misship_ledger to surface deferred-out vs deferred-in invoices
-- relative to each report_period.
--
-- The model emits two row types per (report_period, invoice_number):
--   deferred_out : invoice originated in this period, deferred to another
--   deferred_in  : invoice deferred INTO this period from another
-- A 'flow' column carries the direction so the UI can group/filter.
--
-- Source: main.fact_revenue_adjusted JOIN main.fact_misship_ledger.
-- Kind: VIEW.

MODEL (
  name main.report_misship_analysis,
  kind VIEW,
  dialect duckdb,
  description 'Misship deferred-out vs deferred-in per period'
);

WITH out_flow AS (
  -- The invoice appears in fact_revenue (origin), but the adjusted view has
  -- moved it to a different period.  Read off the ledger.
  SELECT
    l.origin_period            AS report_period,
    'deferred_out'             AS flow,
    l.invoice_number,
    l.domain,
    l.origin_period,
    l.deferred_to_period,
    l.reason,
    l.notes
  FROM main.fact_misship_ledger l
  WHERE l.deferred_to_period IS NOT NULL
    AND l.deferred_to_period <> l.origin_period
),
in_flow AS (
  SELECT
    l.deferred_to_period       AS report_period,
    'deferred_in'              AS flow,
    l.invoice_number,
    l.domain,
    l.origin_period,
    l.deferred_to_period,
    l.reason,
    l.notes
  FROM main.fact_misship_ledger l
  WHERE l.deferred_to_period IS NOT NULL
    AND l.deferred_to_period <> l.origin_period
),
both AS (
  SELECT * FROM out_flow
  UNION ALL
  SELECT * FROM in_flow
)
SELECT
  b.report_period,
  b.flow,
  b.invoice_number,
  b.domain,
  b.origin_period,
  b.deferred_to_period,
  b.reason,
  b.notes,
  COALESCE(SUM(r.ext_inv_val), 0)   AS revenue_usd,
  COALESCE(SUM(r.ext_gm), 0)        AS margin_usd,
  COALESCE(SUM(r.qty_invoiced), 0)  AS qty_invoiced
FROM both b
LEFT JOIN main.fact_revenue_adjusted r
  ON UPPER(TRIM(CAST(r.invoice_number AS VARCHAR))) = b.invoice_number
 AND (b.domain IS NULL OR b.domain = UPPER(TRIM(CAST(r.domain AS VARCHAR))))
 AND r.report_period = b.report_period
GROUP BY b.report_period, b.flow, b.invoice_number, b.domain,
         b.origin_period, b.deferred_to_period, b.reason, b.notes
ORDER BY b.report_period, b.flow, revenue_usd DESC NULLS LAST
