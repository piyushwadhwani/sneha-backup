-- Staging model: map_account
-- Loads the account mapping from the month-snapshot parquet.
-- Keyed on account_code; exposes name and category.
--
-- Required variable: PREPARED_ACCOUNT_MAPPING_PATH

MODEL (
  name reporting_automation.map_account,
  kind FULL,
  dialect duckdb,
  description 'Account mapping: code -> name, category'
);

SELECT DISTINCT
  NULLIF(TRIM(account_code),  '') AS account_code,
  NULLIF(TRIM(account_name),  '') AS account_name,
  NULLIF(TRIM(category),      '') AS category
FROM read_parquet(@PREPARED_ACCOUNT_MAPPING_PATH)
WHERE NULLIF(TRIM(account_code), '') IS NOT NULL
