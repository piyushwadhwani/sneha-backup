-- Mart model: revenue_by_product
-- Monthly revenue summary grouped by product family and product line.
-- Used by export.py as a readable summary CSV and by the Excel report.

MODEL (
  name reporting_automation.revenue_by_product,
  kind FULL,
  dialect duckdb,
  description 'Monthly revenue summary grouped by product family / product line'
);

SELECT
  product_family,
  product_line,
  SUM(revenue_amount)             AS total_revenue,
  SUM(revenue_reporting_currency) AS total_revenue_reporting,
  SUM(quantity)                   AS total_quantity,
  COUNT(DISTINCT order_number)    AS order_count
FROM reporting_automation.curated_revenue
GROUP BY
  product_family,
  product_line
ORDER BY total_revenue DESC
