-- Intermediate model: gl_enriched
-- Joins staged GL transactions to the account mapping.
-- Derives net_amount (debit - credit) and adds mapping_status.
-- No business formatting — that belongs in the mart layer.

MODEL (
  name reporting_automation.gl_enriched,
  kind FULL,
  dialect duckdb,
  description 'GL transactions enriched with account mapping'
);

SELECT
  g.date,
  g.account_code,
  g.description,
  g.debit,
  g.credit,
  g.debit - g.credit             AS net_amount,
  g.reference,
  g.period,
  g.journal_type,
  a.account_name,
  a.category,
  CASE
    WHEN a.account_code IS NULL THEN 'UNMAPPED'
    ELSE 'MAPPED'
  END                            AS mapping_status
FROM reporting_automation.stg_gl g
LEFT JOIN reporting_automation.map_account a ON g.account_code = a.account_code
WHERE g.date         IS NOT NULL
  AND g.account_code IS NOT NULL
