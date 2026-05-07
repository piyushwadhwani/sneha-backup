-- Staging model: stg_gl
-- Reads prepared GL-transactions parquet (produced by prepare_data.py).
-- Casts types; keeps only rows that have at least one side of the entry.
--
-- Required variable: PREPARED_GL_PATH

MODEL (
  name reporting_automation.stg_gl,
  kind FULL,
  dialect duckdb,
  description 'Staged GL transactions: typed and cleaned from prepared parquet'
);

SELECT
  TRY_CAST(date         AS DATE)           AS date,
  NULLIF(TRIM(account_code), '')           AS account_code,
  NULLIF(TRIM(description),  '')           AS description,
  TRY_CAST(debit  AS DECIMAL(15,2))        AS debit,
  TRY_CAST(credit AS DECIMAL(15,2))        AS credit,
  NULLIF(TRIM(reference),    '')           AS reference,
  NULLIF(TRIM(period),       '')           AS period,
  NULLIF(TRIM(journal_type), '')           AS journal_type
FROM read_parquet(@PREPARED_GL_PATH)
WHERE TRY_CAST(date AS DATE) IS NOT NULL
  AND (TRY_CAST(debit AS DECIMAL(15,2)) > 0
    OR TRY_CAST(credit AS DECIMAL(15,2)) > 0)
