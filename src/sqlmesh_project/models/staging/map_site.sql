-- config:
--   kind: table

SELECT DISTINCT
  TRIM(site_code) AS site_code,
  TRIM(site_name) AS site_name,
  TRIM(region) AS site_region,
  TRIM(country) AS site_country,
  COALESCE(TRIM(reporting_currency), TRIM(currency), 'USD') AS reporting_currency
FROM read_xlsx(
  '{{ env_var("SNAPSHOT_DIR") }}/site_mapping.xlsx',
  header=True,
  sheet='{{ var("excel_data_sheet") }}'
)
WHERE TRIM(site_code) IS NOT NULL
