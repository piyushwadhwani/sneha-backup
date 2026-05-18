-- Staging model: stg_misship_ledger
-- Reads the entire fact_misship_ledger (cross-period table) and exposes
-- normalised business keys for the mart_sqldb / fact_revenue_adjusted join.
--
-- Schema contract:
--   invoice_number       VARCHAR  (UPPER/TRIM)
--   domain               VARCHAR  (UPPER/TRIM, NULL if blank)
--   origin_period        VARCHAR  ('YYYY-MM')
--   deferred_to_period   VARCHAR  ('YYYY-MM')
--
-- The ledger is cross-period by design - all rows are surfaced regardless of
-- the current load period, since misship deferrals can shift invoices both
-- forward (deferred_to > origin) and back into previously-loaded periods.

MODEL (
  name main.stg_misship_ledger,
  kind FULL,
  dialect duckdb,
  description 'Misship ledger normalised for fact_revenue_adjusted join (all periods)'
);

SELECT
  UPPER(TRIM(CAST(invoice_number AS VARCHAR)))           AS invoice_number,
  NULLIF(UPPER(TRIM(CAST(domain AS VARCHAR))), '')       AS domain,
  origin_period,
  deferred_to_period
FROM main.fact_misship_ledger
WHERE NULLIF(TRIM(CAST(invoice_number AS VARCHAR)), '') IS NOT NULL
  AND origin_period IS NOT NULL
  AND deferred_to_period IS NOT NULL
