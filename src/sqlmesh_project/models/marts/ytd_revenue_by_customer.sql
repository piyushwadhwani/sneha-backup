-- Mart view: ytd_revenue_by_customer
--
-- YTD revenue summary by customer.  Phase 9 adaptation: source rewired from
-- reporting_automation.curated_revenue_ytd to main.curated_revenue_ytd,
-- which itself is a range-filtered view over main.fact_revenue_adjusted.

MODEL (
  name main.ytd_revenue_by_customer,
  kind VIEW,
  dialect duckdb,
  description 'YTD revenue summary by customer from curated_revenue_ytd'
);

SELECT
  end_cust,
  oem_re,
  billto_cust_name_re,
  channel,
  SUM(ext_inv_val)           AS total_ext_inv_val_ytd,
  SUM(consol_sm_usd)         AS total_consol_sm_ytd,
  SUM(qty_invoiced)          AS total_qty_invoiced_ytd,
  COUNT(*)                   AS row_count_ytd,
  COUNT(DISTINCT inv_yyyymm) AS months_active
FROM main.curated_revenue_ytd
GROUP BY end_cust, oem_re, billto_cust_name_re, channel
ORDER BY total_ext_inv_val_ytd DESC
