-- Test: Item group mapping coverage for the HSIOCFC+HSIOCHN pipeline
-- Alerts when more than 10 % of combined revenue rows have no item_group_new.
-- Returns rows only when the unmapped fraction exceeds the threshold.
SELECT
  COUNT(*) FILTER (WHERE item_group_new IS NULL)           AS unmapped_count,
  COUNT(*)                                                 AS total_count,
  COUNT(*) FILTER (WHERE item_group_new IS NULL) * 100.0
    / NULLIF(COUNT(*), 0)                                  AS pct_unmapped
FROM reporting_automation.revenue_item_group_enriched
HAVING COUNT(*) FILTER (WHERE item_group_new IS NULL) * 100.0
         / NULLIF(COUNT(*), 0) > 10
