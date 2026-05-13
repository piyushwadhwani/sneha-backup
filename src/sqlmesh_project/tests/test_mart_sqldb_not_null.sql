-- Test: core columns in mart_sqldb must not be NULL.
-- Returns rows where any required field is NULL (failures = bad rows).
SELECT COUNT(*) AS failures
FROM reporting_automation.mart_sqldb
WHERE invoice_number IS NULL
   OR sales_order    IS NULL
   OR item_number    IS NULL
   OR domain         IS NULL
   OR ext_inv_val    IS NULL
HAVING COUNT(*) > 0
