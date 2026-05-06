-- config:
--   kind: table

SELECT DISTINCT
  TRIM(item_code) AS item_code,
  TRIM(item_name) AS item_name,
  TRIM(product_family) AS product_family,
  TRIM(product_line) AS product_line
FROM read_xlsx(
  '{{ env_var("SNAPSHOT_DIR") }}/item_mapping.xlsx',
  header=True,
  sheet='{{ var("excel_data_sheet") }}'
)
WHERE TRIM(item_code) IS NOT NULL
