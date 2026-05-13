-- Test: mart_sqldb row count must equal stg_revenue row count.
-- Any difference means rows were dropped or duplicated during enrichment joins.
SELECT ABS(
  (SELECT COUNT(*) FROM reporting_automation.mart_sqldb)
  - (SELECT COUNT(*) FROM reporting_automation.stg_revenue)
) AS row_delta
HAVING row_delta > 0
