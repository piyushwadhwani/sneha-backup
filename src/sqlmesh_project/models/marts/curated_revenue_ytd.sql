-- Mart view: curated_revenue_ytd
--
-- Filters curated_revenue_monthly to the YTD window.  In the warehouse
-- architecture curated_revenue_monthly is itself already range-filtered to
-- the YTD window via @ytd_start / @period, so this view is effectively a
-- pass-through.  Keeping it as a separate VIEW preserves the model lineage
-- that downstream ytd_revenue_by_* models reference.

MODEL (
  name main.curated_revenue_ytd,
  kind VIEW,
  dialect duckdb,
  description 'YTD revenue view (range-filtered curated_revenue_monthly)'
);

SELECT *
FROM main.curated_revenue_monthly
WHERE report_period >= @ytd_start
  AND report_period <= @period
