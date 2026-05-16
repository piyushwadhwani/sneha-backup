MODEL (
  name reporting_automation.ytd_revenue_by_product,
  kind VIEW,
  dialect duckdb,
  description 'YTD revenue summary by product from curated_revenue_ytd'
);

SELECT
  item_group,
  prod_series_re,
  SUM(ext_inv_val)           AS total_ext_inv_val_ytd,
  SUM(consol_sm_usd)         AS total_consol_sm_ytd,
  SUM(qty_invoiced)          AS total_qty_invoiced_ytd,
  COUNT(*)                   AS row_count_ytd,
  COUNT(DISTINCT inv_yyyymm) AS months_with_sales
FROM reporting_automation.curated_revenue_ytd
GROUP BY item_group, prod_series_re
ORDER BY total_ext_inv_val_ytd DESC
