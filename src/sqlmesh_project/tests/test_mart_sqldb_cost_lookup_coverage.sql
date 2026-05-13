-- Test: report rows with no item-cost match from stg_item_cost.
-- Returns count of rows that could not be matched by domain+site+item or domain+item fallback.
-- A non-zero result means DM$, DL, Burden, Landing will be 0 for those rows.
-- Investigate item_cost.parquet (merged ITEMCOST sources) for missing entries.
SELECT
  domain,
  item_number,
  COUNT(*) AS unmapped_rows
FROM reporting_automation.mart_sqldb
WHERE item_cost_match_status = 'UNMAPPED_ITEM_COST'
GROUP BY domain, item_number
HAVING COUNT(*) > 0
ORDER BY unmapped_rows DESC
