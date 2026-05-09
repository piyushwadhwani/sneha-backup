-- Mart model: curated_revenue
-- Final business-ready revenue table for the reporting month.
-- Includes all enriched attributes, FX conversion, and fiscal date parts.
-- This is the stable export surface — column names must not change without
-- updating export.py and the Excel report template.
--
-- Required variable: report_month  (YYYY-MM format)

MODEL (
  name reporting_automation.curated_revenue,
  kind FULL,
  dialect duckdb,
  description 'Final curated revenue for the reporting month'
);

SELECT
  CAST(@report_month AS VARCHAR)                    AS report_month,
  r.source_key,
  r.source_file,
  r.source_domain,
  r.domain,
  r.date,
  r.order_number,
  r.customer_code,
  r.customer_name,
  r.customer_segment,
  r.customer_region,
  r.item_code,
  r.item_name,
  r.product_family,
  r.product_line,
  r.site_code,
  r.site_name,
  r.site_region,
  r.site_country,
  r.reporting_currency,
  r.revenue_amount,
  r.revenue_reporting_currency,
  r.quantity,
  r.transaction_currency                            AS currency,
  EXTRACT(QUARTER FROM r.date)::INTEGER             AS fiscal_quarter,
  EXTRACT(YEAR    FROM r.date)::INTEGER             AS fiscal_year,
  r.mapping_status,
  CURRENT_TIMESTAMP                                 AS loaded_at
FROM reporting_automation.revenue_enriched r
WHERE DATE_TRUNC('month', r.date)
    = DATE_TRUNC('month', CAST(@report_month || '-01' AS DATE))
