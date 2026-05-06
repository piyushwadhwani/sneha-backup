-- config:
--   kind: table
--   columns:
--     revenue_amount:
--       type: decimal(15, 2)
--       checks:
--         - sql: "col >= 0"
--     date:
--       type: date
--       checks:
--         - not_null
--     customer_code:
--       type: varchar
--       checks:
--         - not_null

SELECT
  NULLIF(TRIM(CAST(date AS VARCHAR)), '') AS date,
  NULLIF(TRIM(CAST(customer_code AS VARCHAR)), '') AS customer_code,
  NULLIF(TRIM(CAST(item_code AS VARCHAR)), '') AS item_code,
  NULLIF(TRIM(CAST(site_code AS VARCHAR)), '') AS site_code,
  NULLIF(TRIM(CAST(order_number AS VARCHAR)), '') AS order_number,
  CAST(revenue_amount AS DECIMAL(15, 2)) AS revenue_amount,
  CAST(quantity AS DECIMAL(15, 4)) AS quantity,
  TRIM(currency) AS currency
FROM read_xlsx(
  '{{ env_var("RAW_REVENUE_PATH") }}',
  header=True,
  sheet='{{ var("excel_data_sheet") }}'
)
WHERE CAST(revenue_amount AS DECIMAL(15, 2)) > 0
  AND CAST(date AS DATE) >= CURRENT_DATE - INTERVAL '2 months'
