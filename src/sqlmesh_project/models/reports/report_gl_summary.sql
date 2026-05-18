-- Report model: report_gl_summary
--
-- Phase 12 starter report.  GL account roll-up by account_code with
-- net = debit - credit and absolute magnitude for sorting.  Exercises a
-- different fact table (fact_gl) than the revenue family.
--
-- Source: main.fact_gl.
-- Kind: VIEW.

MODEL (
  name main.report_gl_summary,
  kind VIEW,
  dialect duckdb,
  description 'GL summary by account_code with debit/credit/net per period'
);

SELECT
  report_period,
  account_code,
  description,
  journal_type,
  COUNT(*)                            AS line_count,
  SUM(COALESCE(debit, 0))             AS debit_total,
  SUM(COALESCE(credit, 0))            AS credit_total,
  SUM(COALESCE(debit, 0)) - SUM(COALESCE(credit, 0)) AS net_amount,
  ABS(SUM(COALESCE(debit, 0)) - SUM(COALESCE(credit, 0))) AS net_abs
FROM main.fact_gl
WHERE TRIM(account_code) <> '' AND account_code IS NOT NULL
GROUP BY report_period, account_code, description, journal_type
ORDER BY report_period, net_abs DESC NULLS LAST
