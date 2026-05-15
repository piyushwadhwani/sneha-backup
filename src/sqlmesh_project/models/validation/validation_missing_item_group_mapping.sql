-- Validation: missing item group mappings for HSIOCHN / HSIOCFC revenue.
--
-- In these domains, the source revenue item_group column contains the product
-- code that must map to ItemGroupMapping.PC. Rows here should be reviewed and
-- added to ItemGroupMapping.xlsx when the product code is valid.

MODEL (
  name reporting_automation.validation_missing_item_group_mapping,
  kind FULL,
  dialect duckdb,
  description 'Revenue item_group product codes missing from ItemGroupMapping'
);

WITH revenue_item_group_keys AS (
  SELECT
    'HSIOCFC' AS domain,
    'HSIOCFC_REVENUE' AS source_file,
    NULLIF(TRIM(CAST(pc AS VARCHAR)), '') AS original_pc,
    NULLIF(TRIM(CAST(pg AS VARCHAR)), '') AS original_pg,
    NULLIF(TRIM(CAST(item_group AS VARCHAR)), '') AS revenue_item_group_key
  FROM read_parquet(@prepared_path('hsiocfc_revenue.parquet'))

  UNION ALL

  SELECT
    'HSIOCHN' AS domain,
    'HSIOCHN_REVENUE' AS source_file,
    NULLIF(TRIM(CAST(pc AS VARCHAR)), '') AS original_pc,
    NULLIF(TRIM(CAST(pg AS VARCHAR)), '') AS original_pg,
    NULLIF(TRIM(CAST(item_group AS VARCHAR)), '') AS revenue_item_group_key
  FROM read_parquet(@prepared_path('hsiochn_revenue.parquet'))

 UNION ALL

 SELECT
    'HSIOCAN' AS domain,
    'HSIOCAN_REVENUE' AS source_file,
    NULLIF(TRIM(CAST(pc AS VARCHAR)), '') AS original_pc,
    NULLIF(TRIM(CAST(pg AS VARCHAR)), '') AS original_pg,
    NULLIF(TRIM(CAST(item_group AS VARCHAR)), '') AS revenue_item_group_key
  FROM read_parquet(@prepared_path('hsiocan_revenue.parquet'))
)



SELECT
  r.domain,
  r.source_file,
  r.revenue_item_group_key AS missing_map_pc,
  r.original_pc,
  r.original_pg,
  COUNT(*) AS row_count
FROM revenue_item_group_keys r
LEFT JOIN reporting_automation.map_item_group m
  ON UPPER(TRIM(r.revenue_item_group_key)) = UPPER(TRIM(m.pc))
WHERE r.revenue_item_group_key IS NOT NULL
  AND m.pc IS NULL
GROUP BY
  r.domain,
  r.source_file,
  r.revenue_item_group_key,
  r.original_pc,
  r.original_pg
ORDER BY
  row_count DESC,
  r.domain,
  r.revenue_item_group_key;
