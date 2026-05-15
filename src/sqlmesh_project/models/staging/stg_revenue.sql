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

SELECT
  r.*

FROM reporting_automation.stg_revenue_qad_all_domains_raw r;
