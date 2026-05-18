-- Staging model: map_bill_to_exclude
-- Bill-to codes excluded from revenue reporting, optionally domain-scoped.
-- Source: dim_billto_exclude (SCD-2; filtered to rows valid in @period).

MODEL (
  name main.map_bill_to_exclude,
  kind FULL,
  dialect duckdb,
  description 'Bill-to codes excluded from revenue reporting (SCD-filtered to @period)'
);

SELECT DISTINCT
  COALESCE(UPPER(TRIM(CAST(domain AS VARCHAR))), '')        AS domain,
  UPPER(TRIM(CAST(bill_to_exclude AS VARCHAR)))             AS bill_to_exclude
FROM main.dim_billto_exclude
WHERE NULLIF(TRIM(CAST(bill_to_exclude AS VARCHAR)), '') IS NOT NULL
  AND @period >= valid_from_period
  AND (valid_to_period IS NULL OR @period <= valid_to_period)
