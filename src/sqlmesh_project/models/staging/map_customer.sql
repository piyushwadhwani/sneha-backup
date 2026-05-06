-- config:
--   kind: table

SELECT DISTINCT
  TRIM(customer_code) AS customer_code,
  TRIM(customer_name) AS customer_name,
  TRIM(region) AS customer_region,
  TRIM(segment) AS customer_segment,
  CAST(NULL AS DECIMAL(5, 2)) AS mapping_fx_rate
FROM read_xlsx(
  '{{ env_var("SNAPSHOT_DIR") }}/customer_mapping.xlsx',
  header=True,
  sheet='{{ var("excel_data_sheet") }}'
)
WHERE TRIM(customer_code) IS NOT NULL
