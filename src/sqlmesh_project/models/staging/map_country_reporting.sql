-- Staging model: map_country_reporting
-- Ship-to country to reporting country label lookup.
-- Mirrors Ledger!AQ:AR: ship_to_country_key -> country_re.
-- Source: mappings/current/country_lookup.xlsx prepared to parquet.

MODEL (
  name reporting_automation.map_country_reporting,
  kind FULL,
  dialect duckdb,
  description 'Ship-to country to country_re reporting label lookup'
);

SELECT
  ship_to_country_key,
  country_re
FROM (
  SELECT
    UPPER(TRIM(CAST(ship_to_country_key AS VARCHAR))) AS ship_to_country_key,
    TRIM(CAST(country_re                AS VARCHAR))  AS country_re,
    ROW_NUMBER() OVER (
      PARTITION BY UPPER(TRIM(CAST(ship_to_country_key AS VARCHAR)))
      ORDER BY (SELECT NULL)
    ) AS rn
  FROM read_parquet(@prepared_path('country_lookup.parquet'))
  WHERE NULLIF(TRIM(CAST(ship_to_country_key AS VARCHAR)), '') IS NOT NULL
)
WHERE rn = 1
