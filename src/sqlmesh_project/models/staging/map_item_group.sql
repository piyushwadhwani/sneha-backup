-- Staging model: ItemGroupMapping
-- Loads the ItemGroupMapping from the month snapshot (or current fallback).
-- Keyed on PC; exposes pg_mapped and item_group_mapped for downstream joins.
--
-- Required env vars:
--   ITEM_GROUP_MAPPING_PATH — absolute path to ItemGroupMapping.xlsx
--   EXCEL_DATA_SHEET        — sheet name (default: Sheet1)

MODEL (
  name reporting_automation.map_item_group,
  kind FULL,
  dialect duckdb,
  description 'ItemGroupMapping: PC -> PG + Item Group lookup table'
);

SELECT DISTINCT
  NULLIF(TRIM(CAST("PC"        AS VARCHAR)), '') AS pc,
  NULLIF(TRIM(CAST("PG"        AS VARCHAR)), '') AS pg_mapped,
  NULLIF(TRIM(CAST("ItemGroup" AS VARCHAR)), '') AS item_group_mapped
FROM read_xlsx(
  @ITEM_GROUP_MAPPING_PATH,
  header      = True,
  sheet       = @EXCEL_DATA_SHEET,
  all_varchar = True
)
WHERE NULLIF(TRIM(CAST("PC" AS VARCHAR)), '') IS NOT NULL
