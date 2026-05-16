-- Mart model: curated_revenue_monthly
-- Accumulates YTD revenue by unioning:
--   1. Current month: reporting_automation.mart_sqldb (rebuilt fresh each run)
--   2. Prior months:  finalized mart_sqldb.parquet files from FINALIZED_ROOT
--
-- The @ytd_prior_months_union() macro resolves the prior-month parquet paths at
-- plan time using the FINALIZED_ROOT and YTD_START_YYYYMM SQLMesh variables.
-- If no prior parquets exist (first month of year), the macro contributes zero rows.
--
-- Re-running the same month is safe: mart_sqldb is always rebuilt by SQLMesh,
-- so there is no duplication from the current-month branch.

MODEL (
  name reporting_automation.curated_revenue_monthly,
  kind FULL,
  dialect duckdb,
  description 'YTD accumulated revenue: current mart_sqldb UNION ALL finalized prior months'
);

SELECT * FROM reporting_automation.mart_sqldb
UNION ALL
@ytd_prior_months_union()
