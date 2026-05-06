-- config:
--   kind: table
--   columns:
--     debit:
--       type: decimal(15, 2)
--       checks:
--         - sql: "col >= 0"
--     credit:
--       type: decimal(15, 2)
--       checks:
--         - sql: "col >= 0"

SELECT
  NULLIF(TRIM(CAST(date AS VARCHAR)), '') AS date,
  NULLIF(TRIM(CAST(account_code AS VARCHAR)), '') AS account_code,
  TRIM(description) AS description,
  CAST(debit AS DECIMAL(15, 2)) AS debit,
  CAST(credit AS DECIMAL(15, 2)) AS credit,
  TRIM(reference) AS reference,
  TRIM(period) AS period,
  TRIM(journal_type) AS journal_type
FROM read_xlsx(
  '{{ env_var("RAW_GL_PATH") }}',
  header=True,
  sheet='{{ var("excel_data_sheet") }}'
)
WHERE (CAST(debit AS DECIMAL(15, 2)) > 0 OR CAST(credit AS DECIMAL(15, 2)) > 0)
