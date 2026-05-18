-- Staging model: map_item_group
-- ItemGroupMapping: PC -> PG + Item Group lookup table.
-- Source: dim_item_group_mapping (SCD-2; filtered to rows valid in @period).

MODEL (
  name main.map_item_group,
  kind FULL,
  dialect duckdb,
  description 'ItemGroupMapping: PC -> PG + Item Group lookup table'
);

SELECT DISTINCT
  NULLIF(TRIM(CAST(pc         AS VARCHAR)), '') AS pc,
  NULLIF(TRIM(CAST(pg         AS VARCHAR)), '') AS pg_mapped,
  NULLIF(TRIM(CAST(item_group AS VARCHAR)), '') AS item_group_mapped
FROM main.dim_item_group_mapping
WHERE NULLIF(TRIM(CAST(pc AS VARCHAR)), '') IS NOT NULL
  AND @period >= valid_from_period
  AND (valid_to_period IS NULL OR @period <= valid_to_period)
