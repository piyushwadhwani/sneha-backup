-- Mart model: revenue_by_region
-- Monthly revenue summary grouped by customer region.
-- Includes each region's share of total monthly revenue.
-- Used by export.py as a readable summary CSV and by the Excel report.

MODEL (
  name reporting_automation.revenue_by_region,
  kind FULL,
  dialect duckdb,
  description 'Monthly revenue summary grouped by customer region with share of total'
);

SELECT
  customer_region,
  SUM(revenue_amount)             AS total_revenue,
  SUM(revenue_reporting_currency) AS total_revenue_reporting,
  SUM(quantity)                   AS total_quantity,
  SUM(revenue_amount)
    / NULLIF(SUM(SUM(revenue_amount)) OVER (), 0) AS pct_of_total
FROM reporting_automation.curated_revenue
GROUP BY customer_region
ORDER BY total_revenue DESC
