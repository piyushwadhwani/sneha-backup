-- Staging model: map_site
-- Loads the site mapping from the month-snapshot parquet.
-- Keyed on site_code; exposes name, region, country, reporting_currency.
--
-- Path resolved via @prepared_path macro from report_month or PREPARED_DATA_DIR

MODEL (
  name reporting_automation.map_site,
  kind FULL,
  dialect duckdb,
  description 'Site mapping: code -> name, region, country, reporting_currency'
);

SELECT DISTINCT
  NULLIF(TRIM(CAST(site_code AS VARCHAR)), '') AS site_code,
  NULLIF(TRIM(CAST(site_name AS VARCHAR)), '') AS site_name,
  NULLIF(TRIM(CAST(region AS VARCHAR)),    '') AS site_region,
  NULLIF(TRIM(CAST(country AS VARCHAR)),   '') AS site_country,
  COALESCE(
    NULLIF(TRIM(CAST(reporting_currency AS VARCHAR)), ''),
    NULLIF(TRIM(CAST(currency AS VARCHAR)),           ''),
    'USD'
  )                                        AS reporting_currency
FROM read_parquet(@prepared_path('site_mapping.parquet'))
WHERE NULLIF(TRIM(CAST(site_code AS VARCHAR)), '') IS NOT NULL
