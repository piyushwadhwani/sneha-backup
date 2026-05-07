-- Test: No NULL values in critical backlog columns
-- Returns rows only when failures exist (SQLMesh audit pattern).
SELECT COUNT(*) AS failures
FROM reporting_automation.curated_backlog
WHERE snapshot_date  IS NULL
   OR order_number   IS NULL
   OR customer_code  IS NULL
   OR order_value    IS NULL
HAVING COUNT(*) > 0
