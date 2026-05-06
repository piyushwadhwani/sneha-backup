-- config:
--   kind: table
--   columns:
--     order_value:
--       type: decimal(15, 2)
--       checks:
--         - sql: "col >= 0"
--     snapshot_date:
--       type: date
--       checks:
--         - not_null

SELECT
  NULLIF(TRIM(CAST(snapshot_date AS VARCHAR)), '') AS snapshot_date,
  NULLIF(TRIM(CAST(customer_code AS VARCHAR)), '') AS customer_code,
  NULLIF(TRIM(CAST(item_code AS VARCHAR)), '') AS item_code,
  NULLIF(TRIM(CAST(site_code AS VARCHAR)), '') AS site_code,
  NULLIF(TRIM(CAST(order_number AS VARCHAR)), '') AS order_number,
  CAST(order_value AS DECIMAL(15, 2)) AS order_value,
  CAST(quantity AS DECIMAL(15, 4)) AS quantity,
  CAST(expected_ship_date AS DATE) AS expected_ship_date
FROM read_xlsx(
  '{{ env_var("RAW_BACKLOG_PATH") }}',
  header=True,
  sheet='{{ var("excel_data_sheet") }}'
)
WHERE CAST(order_value AS DECIMAL(15, 2)) > 0
