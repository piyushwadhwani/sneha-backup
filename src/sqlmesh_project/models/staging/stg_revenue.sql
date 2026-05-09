-- Staging model: stg_revenue
-- Reads prepared revenue parquet (produced by prepare_data.py from raw Excel).
-- Column names are already normalised by Polars; this model only casts types
-- and removes blanks. No business joins here.
--
-- Path resolved via @prepared_path macro from report_month or PREPARED_DATA_DIR

MODEL (
  name reporting_automation.stg_revenue,
  kind FULL,
  dialect duckdb,
  description 'Staged revenue: typed and cleaned from prepared parquet'
);

MODEL (
  name reporting_automation.stg_revenue_qad_all_domains,
  kind FULL,
  dialect duckdb,
  description 'Clean QAD revenue detail across all domains with CHN/CFC item group correction'
);

SELECT
  r.* EXCLUDE (pg, item_group),

  r.pg AS pg_original,
  r.item_group AS item_group_original,

  CASE
    WHEN r.source_domain IN ('HSIOCHN', 'HSIOCFC')
      THEN COALESCE(m.pg_mapped, r.pg)
    ELSE r.pg
  END AS pg,

  CASE
    WHEN r.source_domain IN ('HSIOCHN', 'HSIOCFC')
      THEN COALESCE(m.item_group_mapped, r.item_group)
    ELSE r.item_group
  END AS item_group,

  CASE
    WHEN r.source_domain NOT IN ('HSIOCHN', 'HSIOCFC') THEN 'NOT_REQUIRED'
    WHEN r.pc IS NULL THEN 'NO_PC'
    WHEN m.pc IS NOT NULL THEN 'MAPPED'
    ELSE 'UNMAPPED'
  END AS item_group_mapping_status

FROM reporting_automation.stg_revenue_qad_all_domains_raw r
LEFT JOIN reporting_automation.map_item_group m
  ON UPPER(TRIM(r.pc)) = UPPER(TRIM(m.pc));