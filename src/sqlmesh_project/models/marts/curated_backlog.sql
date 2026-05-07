-- Mart model: curated_backlog
-- Final business-ready backlog table for the reporting month snapshot.
-- Includes backlog age (days until expected ship) and fiscal date parts.
-- This is the stable export surface — column names must not change without
-- updating export.py and the Excel report template.
--
-- Required variable: report_month  (YYYY-MM format)

MODEL (
  name reporting_automation.curated_backlog,
  kind FULL,
  dialect duckdb,
  description 'Final curated backlog for the reporting month'
);

SELECT
  CAST(@report_month AS VARCHAR)                             AS report_month,
  b.snapshot_date,
  b.order_number,
  b.customer_code,
  b.customer_name,
  b.customer_segment,
  b.customer_region,
  b.item_code,
  b.item_name,
  b.product_family,
  b.product_line,
  b.site_code,
  b.site_name,
  b.site_region,
  b.site_country,
  b.reporting_currency,
  b.order_value,
  b.order_value_reporting_currency,
  b.quantity,
  b.expected_ship_date,
  DATEDIFF('day', b.snapshot_date, b.expected_ship_date)    AS backlog_age_days,
  EXTRACT(QUARTER FROM b.snapshot_date)::INTEGER            AS fiscal_quarter,
  EXTRACT(YEAR    FROM b.snapshot_date)::INTEGER            AS fiscal_year,
  b.mapping_status,
  CURRENT_TIMESTAMP                                         AS loaded_at
FROM reporting_automation.backlog_enriched b
