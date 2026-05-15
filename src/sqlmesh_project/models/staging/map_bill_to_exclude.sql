-- Staging model: map_bill_to_exclude
-- Loads Bill To codes that are excluded from revenue reporting.
-- Source: mappings/current/BillToExclude.xlsx prepared to parquet.
--
-- Columns in source file: DOMAIN, BILL_TO_EXCLUDE
-- Normalization: both columns are UPPER(TRIM) so comparisons are
-- case- and whitespace-insensitive downstream.
--
-- A blank/null DOMAIN in the exclude list means the exclusion applies
-- globally (all domains).  A non-blank DOMAIN restricts the exclusion
-- to that domain only.

MODEL (
  name reporting_automation.map_bill_to_exclude,
  kind FULL,
  dialect duckdb,
  description 'Bill-to codes excluded from revenue reporting, optionally domain-scoped'
);

SELECT DISTINCT
  COALESCE(UPPER(TRIM(CAST(domain          AS VARCHAR))), '') AS domain,
  UPPER(TRIM(CAST(bill_to_exclude          AS VARCHAR)))      AS bill_to_exclude
FROM read_parquet(@prepared_path('bill_to_exclude.parquet'))
WHERE NULLIF(TRIM(CAST(bill_to_exclude AS VARCHAR)), '') IS NOT NULL
