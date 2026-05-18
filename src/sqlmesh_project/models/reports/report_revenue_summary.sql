-- Report model: report_revenue_summary
--
-- Phase 12 starter report.  Per-period revenue rollup by customer and OEM.
-- One row per (report_period, end_cust, oem_re, channel).
--
-- Source: main.fact_revenue_adjusted (misship-applied).
-- Kind: VIEW — derivation is cheap and we want fresh data every refresh.
-- The runner restates this model with `restate_models=[...]` on each
-- Refresh All; per-period filtering happens at query time via WHERE
-- report_period = @period in src.reports.base.Report.query().

MODEL (
  name main.report_revenue_summary,
  kind VIEW,
  dialect duckdb,
  description 'Revenue summary by end_cust + OEM + channel, per report_period'
);

SELECT
  report_period,
  end_cust,
  oem_re,
  channel,
  COUNT(*)                                AS invoice_lines,
  COUNT(DISTINCT invoice_number)          AS invoices,
  SUM(qty_invoiced)                       AS qty_invoiced,
  SUM(ext_inv_val)                        AS revenue_usd,
  SUM(ext_gm)                             AS margin_usd,
  CASE
    WHEN SUM(ext_inv_val) = 0 OR SUM(ext_inv_val) IS NULL THEN NULL
    ELSE SUM(ext_gm) / SUM(ext_inv_val)
  END                                     AS margin_pct
FROM main.fact_revenue_adjusted
GROUP BY report_period, end_cust, oem_re, channel
ORDER BY report_period, revenue_usd DESC NULLS LAST
