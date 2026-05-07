-- Mart model: revenue_by_customer
-- Monthly revenue summary grouped by customer.
-- Used by export.py as a readable summary CSV and by the Excel report.
-- Derived entirely from curated_revenue; safe to re-run without side effects.

MODEL (
  name reporting_automation.revenue_by_customer,
  kind FULL,
  dialect duckdb,
  description 'Monthly revenue summary grouped by customer'
);

SELECT
  customer_name,
  customer_segment,
  customer_region,
  SUM(revenue_amount)                                        AS total_revenue,
  SUM(revenue_reporting_currency)                            AS total_revenue_reporting,
  SUM(quantity)                                              AS total_quantity,
  COUNT(DISTINCT order_number)                               AS order_count,
  SUM(revenue_amount)
    / NULLIF(COUNT(DISTINCT order_number), 0)                AS avg_order_value
FROM reporting_automation.curated_revenue
GROUP BY
  customer_name,
  customer_segment,
  customer_region
ORDER BY total_revenue DESC
