-- Mart model: curated_revenue
-- Stable export surface for the reporting month.
-- Selects all columns from mart_sqldb so downstream export.py and report
-- templates receive the fully enriched SQL DB 2026 grain without changes.

MODEL (
  name reporting_automation.curated_revenue,
  kind FULL,
  dialect duckdb,
  description 'Final curated revenue for the reporting month (sourced from mart_sqldb)'
);

SELECT
  m.*
FROM reporting_automation.mart_sqldb m
