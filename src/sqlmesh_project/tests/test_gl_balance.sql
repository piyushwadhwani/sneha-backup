-- Test: GL debit and credit values must be non-negative
-- A negative debit or credit indicates a data quality problem in the source file.
-- Returns rows only when failures exist.
SELECT COUNT(*) AS failures
FROM reporting_automation.curated_gl
WHERE debit  < 0
   OR credit < 0
HAVING COUNT(*) > 0
