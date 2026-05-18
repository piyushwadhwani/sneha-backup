-- Report model: report_fact_revenue_adjusted
--
-- Full per-period export of main.fact_revenue_adjusted.  This is a thin
-- passthrough view so the report framework can attach a SHA / restate it
-- like every other report model, but no aggregation or column trimming is
-- done -- the goal is a complete export of every row for the period.
--
-- Source: main.fact_revenue_adjusted (misship-applied).
-- Kind: VIEW.

MODEL (
  name main.report_fact_revenue_adjusted,
  kind VIEW,
  dialect duckdb,
  description 'Full export of fact_revenue_adjusted (misship-applied revenue rows)'
);

SELECT *
FROM main.fact_revenue_adjusted
