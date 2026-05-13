-- -- Mart model: curated_revenue
-- -- Final business-ready revenue table for the reporting month.
-- -- Includes all enriched attributes, FX conversion, and fiscal date parts.
-- -- This is the stable export surface — column names must not change without
-- -- updating export.py and the Excel report template.
-- --
-- -- Required variable: report_month  (YYYY-MM format)

MODEL (
  name reporting_automation.curated_revenue,
  kind FULL,
  dialect duckdb,
  description 'Final curated revenue for the reporting month'
);

SELECT
  r.*
FROM reporting_automation.stg_revenue r
