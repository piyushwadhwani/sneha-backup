-- Staging model: stg_revenue
-- Reads prepared revenue parquet (produced by prepare_data.py from raw Excel).
-- Column names are already normalised by Polars; this model only casts types
-- and removes blanks. No business joins here.
--
-- Bill To exclusion: rows whose bill_to code appears in map_bill_to_exclude
-- (for the matching domain, or globally when domain is blank) are removed here
-- before any downstream joins or curated output. This is the earliest possible
-- exclusion point in the SQL pipeline and applies to all revenue domains.
--
-- Path resolved via @prepared_path macro from report_month or PREPARED_DATA_DIR

MODEL (
  name reporting_automation.stg_revenue,
  kind FULL,
  dialect duckdb,
  description 'Staged revenue: typed and cleaned from prepared parquet, with Bill To exclusions applied'
);

SELECT
  r.*

FROM reporting_automation.stg_revenue_qad_all_domains_raw r
WHERE NOT EXISTS (
  SELECT 1
  FROM reporting_automation.map_bill_to_exclude excl
  WHERE excl.bill_to_exclude = UPPER(TRIM(CAST(r.bill_to AS VARCHAR)))
    AND (
      excl.domain = ''
      OR excl.domain = UPPER(TRIM(CAST(r.domain AS VARCHAR)))
    )
)
