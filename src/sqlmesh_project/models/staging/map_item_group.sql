-- Staging model: map_item_group
-- Loads the ItemGroupMapping from the month-snapshot parquet.
-- Keyed on PC; exposes pg_mapped and item_group_mapped for downstream joins.
-- Optional: pipeline continues with item_group = NULL when this file is absent.
--
-- Path resolved via @prepared_path macro from report_month or PREPARED_DATA_DIR

MODEL (
  name reporting_automation.map_item_group,
  kind FULL,
  dialect duckdb,
  description 'ItemGroupMapping: PC -> PG + Item Group lookup table'
);

SELECT DISTINCT
  NULLIF(TRIM(CAST(pc         AS VARCHAR)), '') AS pc,
  NULLIF(TRIM(CAST(pg         AS VARCHAR)), '') AS pg_mapped,
  NULLIF(TRIM(CAST(item_group AS VARCHAR)), '') AS item_group_mapped
FROM read_parquet(@prepared_path('item_group_mapping.parquet'))
WHERE NULLIF(TRIM(CAST(pc AS VARCHAR)), '') IS NOT NULL
