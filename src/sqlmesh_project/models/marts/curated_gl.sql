-- Mart model: curated_gl
-- Final business-ready GL transactions table for the reporting month.
-- Includes account classification and fiscal date parts.
-- This is the stable export surface — column names must not change without
-- updating export.py and the Excel report template.
--
-- Required variable: report_month  (YYYY-MM format)

MODEL (
  name reporting_automation.curated_gl,
  kind FULL,
  dialect duckdb,
  description 'Final curated GL transactions for the reporting month'
);

SELECT
  CAST(@report_month AS VARCHAR)                    AS report_month,
  g.date,
  g.account_code,
  g.account_name,
  g.category,
  g.description,
  g.debit,
  g.credit,
  g.net_amount,
  g.reference,
  g.period,
  g.journal_type,
  EXTRACT(QUARTER FROM g.date)::INTEGER             AS fiscal_quarter,
  EXTRACT(YEAR    FROM g.date)::INTEGER             AS fiscal_year,
  g.mapping_status,
  CURRENT_TIMESTAMP                                 AS loaded_at
FROM reporting_automation.gl_enriched g
WHERE DATE_TRUNC('month', g.date)
    = DATE_TRUNC('month', CAST(@report_month || '-01' AS DATE))
