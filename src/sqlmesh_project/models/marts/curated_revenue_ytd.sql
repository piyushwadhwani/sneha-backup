-- Mart view: curated_revenue_ytd
-- Filters curated_revenue_monthly to the YTD window:
--   inv_yyyymm BETWEEN @ytd_start_yyyymm() AND @report_yyyymm() (both inclusive)
--
-- inv_yyyymm is INTEGER; both macro bounds are integer literals, so comparison
-- is exact with no implicit string casting.

MODEL (
  name reporting_automation.curated_revenue_ytd,
  kind VIEW,
  dialect duckdb,
  description 'YTD revenue view: curated_revenue_monthly filtered to ytd_start → report_month'
);

SELECT *
FROM reporting_automation.curated_revenue_monthly
WHERE inv_yyyymm >= @ytd_start_yyyymm()
  AND inv_yyyymm <= @report_yyyymm()
