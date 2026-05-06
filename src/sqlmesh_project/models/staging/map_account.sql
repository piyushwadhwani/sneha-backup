-- config:
--   kind: table

SELECT DISTINCT
  TRIM(account_code) AS account_code,
  TRIM(account_name) AS account_name,
  TRIM(category) AS category
FROM read_xlsx(
  '{{ env_var("SNAPSHOT_DIR") }}/account_mapping.xlsx',
  header=True,
  sheet='{{ var("excel_data_sheet") }}'
)
WHERE TRIM(account_code) IS NOT NULL
