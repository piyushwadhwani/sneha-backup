-- Report model: report_revenue_by_oem
--
-- Phase 12 starter report.  Per-period revenue by OEM with a per-period
-- subtotal row (channel='__ALL__').  Demonstrates GROUP BY + UNION ALL
-- rollup pattern.
--
-- Source: main.fact_revenue_adjusted.
-- Kind: VIEW.

MODEL (
  name main.report_revenue_by_oem,
  kind VIEW,
  dialect duckdb,
  description 'Revenue by OEM with channel rollup'
);

WITH detail AS (
  SELECT
    report_period,
    oem_re,
    channel,
    SUM(ext_inv_val) AS revenue_usd,
    SUM(ext_gm)      AS margin_usd,
    COUNT(*)         AS line_count
  FROM main.fact_revenue_adjusted
  GROUP BY report_period, oem_re, channel
),
rollup AS (
  SELECT
    report_period,
    oem_re,
    '__ALL__' AS channel,
    SUM(revenue_usd) AS revenue_usd,
    SUM(margin_usd)  AS margin_usd,
    SUM(line_count)  AS line_count
  FROM detail
  GROUP BY report_period, oem_re
)
SELECT * FROM detail
UNION ALL
SELECT * FROM rollup
ORDER BY report_period, oem_re, channel
