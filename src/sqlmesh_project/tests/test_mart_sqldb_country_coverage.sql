-- Test: report ship-to countries with no country_re mapping.
-- Returns unmapped country codes and their row counts for audit purposes.
SELECT
  ship_to_country,
  COUNT(*) AS unmapped_rows
FROM reporting_automation.mart_sqldb
WHERE country_mapping_status = 'UNMAPPED'
  AND ship_to_country IS NOT NULL
GROUP BY ship_to_country
HAVING COUNT(*) > 0
ORDER BY unmapped_rows DESC
