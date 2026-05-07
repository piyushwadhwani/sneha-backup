-- Mart model: item_group_qc
-- Quality-check summary table for the Item Group mapping pipeline.
-- One row per source_file + PC value combination, showing how many rows
-- were mapped vs NULL (unmapped).
--
-- This model is the terminal output of the item group pipeline.
-- The Python runner queries this table and prints the formatted QC report.

MODEL (
  name reporting_automation.item_group_qc,
  kind FULL,
  dialect duckdb,
  description 'Item Group mapping quality-check: per-file NULL item_group_new counts'
);

-- Per-file, per-PC breakdown
SELECT
  source_file,
  pc,
  item_group_mapping_status,
  COUNT(*)                                         AS row_count,
  COUNT(*) FILTER (WHERE item_group_new IS NULL)   AS null_item_group_count,
  COUNT(*) FILTER (WHERE item_group_new IS NOT NULL) AS mapped_item_group_count
FROM reporting_automation.revenue_item_group_enriched
GROUP BY
  source_file,
  pc,
  item_group_mapping_status
ORDER BY
  source_file,
  null_item_group_count DESC,
  pc
