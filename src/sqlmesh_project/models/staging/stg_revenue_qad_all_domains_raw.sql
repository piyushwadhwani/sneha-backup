-- Staging model: stg_revenue_qad_all_domains
-- Reads the merged prepared revenue parquet and preserves all detailed QAD
-- invoice/order fields across every enabled domain.  Intended for SQL DB
-- 2026 automation and ad-hoc cross-domain analysis.
--
-- Source traceability columns (source_key, source_file, source_domain, domain)
-- are stamped by prepare_data.py before the parquet is written.
--
-- Path resolved via @prepared_path macro from report_month or PREPARED_DATA_DIR

MODEL (
  name reporting_automation.stg_revenue_qad_all_domains_raw,
  kind FULL,
  dialect duckdb,
  description 'Full QAD revenue detail across all domains with source traceability'
);

select * from reporting_automation.stg_hsiocan_revenue
UNION ALL
select * from reporting_automation.stg_hsiousa_revenue
UNION ALL
select * from reporting_automation.stg_hsiochn_revenue
UNION ALL
select * from reporting_automation.stg_hsiocfc_revenue

