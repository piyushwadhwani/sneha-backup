-- Mart model: fact_gl
-- Per-period GL mart, partitioned by report_period.
-- The materialised table IS main.fact_gl (the warehouse partition store).
--
-- raw_gl is the in-memory GL DataFrame from prepare_data (which already
-- maps trial-balance columns to fact_gl shape and snake-cases headers).
-- @period drives the source-row filter via raw_gl.report_period.

MODEL (
  name main.fact_gl,
  kind INCREMENTAL_BY_PARTITION,
  partitioned_by report_period,
  dialect duckdb,
  description 'Per-period GL mart (warehouse fact_gl table)'
);

SELECT
  report_period,
  TRY_CAST(date AS DATE)                             AS date,
  NULLIF(TRIM(CAST(account_code AS VARCHAR)), '')    AS account_code,
  NULLIF(TRIM(CAST(description AS VARCHAR)), '')     AS description,
  TRY_CAST(debit AS DOUBLE)                          AS debit,
  TRY_CAST(credit AS DOUBLE)                         AS credit,
  NULLIF(TRIM(CAST(reference AS VARCHAR)), '')       AS reference,
  report_period                                      AS period,
  NULLIF(TRIM(CAST(journal_type AS VARCHAR)), '')    AS journal_type,
  CAST(NULL AS VARCHAR)                              AS load_run_id,
  CURRENT_TIMESTAMP                                  AS loaded_at
FROM main.raw_gl
WHERE report_period = @period
  AND TRIM(CAST(account_code AS VARCHAR)) <> ''
