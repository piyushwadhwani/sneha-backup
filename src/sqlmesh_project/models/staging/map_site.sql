-- Staging model: map_site
-- Loads the site mapping from the month-snapshot parquet.
-- Keyed on site_code; exposes name, region, country, reporting_currency.
--
-- Required variable: PREPARED_SITE_MAPPING_PATH

MODEL (
  name reporting_automation.map_site,
  kind FULL,
  dialect duckdb,
  description 'Site mapping: code -> name, region, country, reporting_currency'
);

SELECT DISTINCT
  NULLIF(TRIM(site_code),             '') AS site_code,
  NULLIF(TRIM(site_name),             '') AS site_name,
  NULLIF(TRIM(region),                '') AS site_region,
  NULLIF(TRIM(country),               '') AS site_country,
  COALESCE(
    NULLIF(TRIM(reporting_currency),  ''),
    NULLIF(TRIM(currency),            ''),
    'USD'
  )                                        AS reporting_currency
FROM read_parquet(@PREPARED_SITE_MAPPING_PATH)
WHERE NULLIF(TRIM(site_code), '') IS NOT NULL
