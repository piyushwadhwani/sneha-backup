-- Mart model: gl_summary
-- Monthly GL summary grouped by account category.
-- Shows total debits, credits, net amount, and transaction count per category.
-- Used by export.py as a readable summary CSV and by the Excel report.

MODEL (
  name reporting_automation.gl_summary,
  kind FULL,
  dialect duckdb,
  description 'Monthly GL summary grouped by account category'
);

SELECT
  category,
  SUM(debit)            AS total_debit,
  SUM(credit)           AS total_credit,
  SUM(net_amount)       AS total_net_amount,
  COUNT(*)              AS transaction_count
FROM reporting_automation.curated_gl
GROUP BY category
ORDER BY category
