-- Mart view: ytd_revenue_by_month
--
-- YTD revenue summary by month with running cumulative total.
-- Phase 9 adaptation: source rewired to main.curated_revenue_ytd.

MODEL (
  name main.ytd_revenue_by_month,
  kind VIEW,
  dialect duckdb,
  description 'YTD revenue summary by month with running cumulative total'
);

SELECT
  inv_yyyymm,
  SUM(ext_inv_val)   AS monthly_ext_inv_val,
  SUM(consol_sm_usd) AS monthly_consol_sm,
  SUM(qty_invoiced)  AS monthly_qty_invoiced,
  COUNT(*)           AS row_count,
  SUM(SUM(ext_inv_val)) OVER (ORDER BY inv_yyyymm) AS cumulative_ext_inv_val
FROM main.curated_revenue_ytd
GROUP BY inv_yyyymm
ORDER BY inv_yyyymm
