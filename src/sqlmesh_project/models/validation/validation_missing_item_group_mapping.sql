-- Validation: missing item group mappings for HSIOCHN / HSIOCFC revenue.
--
-- In these two domains, the source revenue item_group column contains the
-- product code (PC) that must map to ItemGroupMapping.PC.  stg_revenue
-- looks up the mapping; any unmatched PC is assigned item_group='OTH' as a
-- fallback.  This validation surfaces every such row so a reviewer can add
-- the missing PC to ItemGroupMapping.xlsx.
--
-- HSIOCAN is intentionally excluded: its `item_group` column from QAD is
-- already the final value (no PC translation needed).
--
-- Output columns:
--   missing_map_pc   - the PC code that has no mapping row
--   fallback_pg      - the PG used when the mapping was missing (raw QAD pg)
--   fallback_item_group - always 'OTH' (matches stg_revenue fallback)
--   row_count        - how many revenue rows are affected
--
-- Phase 9 adaptation:
--   * Original read three per-domain parquets via @prepared_path('hsio*_revenue.parquet').
--     New source is main.raw_revenue (the in-warehouse table registered by
--     run_sqlmesh.py from prepare_data.prepare()['revenue']) filtered by domain.
--   * map_item_group is the SCD-filtered staging model (Phase 8); its column
--     'pc' is the lookup key.
--   * Kind is INCREMENTAL_BY_TIME_RANGE on period_start so per-period restate
--     matches the orchestrator's plan shape and the output is keyed by
--     report_period for the Validation UI.

MODEL (
  name main.validation_missing_item_group_mapping,
  kind INCREMENTAL_BY_TIME_RANGE (
    time_column period_start
  ),
  dialect duckdb,
  description 'Revenue item_group product codes missing from ItemGroupMapping'
);

WITH revenue_item_group_keys AS (
  SELECT
    r.report_period                                            AS report_period,
    CAST(r.report_period || '-01' AS DATE)                     AS period_start,
    UPPER(TRIM(CAST(r.domain AS VARCHAR)))                     AS domain,
    UPPER(TRIM(CAST(r.domain AS VARCHAR))) || '_REVENUE'       AS source_file,
    NULLIF(TRIM(CAST(r.pc AS VARCHAR)), '')                    AS original_pc,
    NULLIF(TRIM(CAST(r.pg AS VARCHAR)), '')                    AS original_pg,
    NULLIF(TRIM(CAST(r.item_group AS VARCHAR)), '')            AS revenue_item_group_key
  FROM main.raw_revenue r
  WHERE UPPER(TRIM(CAST(r.domain AS VARCHAR))) IN ('HSIOCFC', 'HSIOCHN')
    AND CAST(r.report_period || '-01' AS DATE) BETWEEN @start_ds AND @end_ds
)

SELECT
  r.report_period,
  r.period_start,
  r.domain,
  r.source_file,
  r.revenue_item_group_key AS missing_map_pc,
  r.original_pc,
  r.original_pg                                      AS fallback_pg,
  CAST('OTH' AS VARCHAR)                             AS fallback_item_group,
  COUNT(*) AS row_count
FROM revenue_item_group_keys r
LEFT JOIN main.map_item_group m
  ON UPPER(TRIM(r.revenue_item_group_key)) = UPPER(TRIM(m.pc))
WHERE r.revenue_item_group_key IS NOT NULL
  AND m.pc IS NULL
GROUP BY
  r.report_period,
  r.period_start,
  r.domain,
  r.source_file,
  r.revenue_item_group_key,
  r.original_pc,
  r.original_pg
ORDER BY
  row_count DESC,
  r.domain,
  r.revenue_item_group_key;
