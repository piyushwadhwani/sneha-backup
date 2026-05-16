-- Staging model: stg_misship_ledger
-- Reads the mis-ship ledger CSV at the path resolved by the @misship_ledger_select()
-- macro (defaults to data/misship_ledger.csv).  Only active rows are surfaced.
--
-- Columns:
--   invoice_number              VARCHAR  (UPPER/TRIM)
--   domain                      VARCHAR  (UPPER/TRIM, NULL if blank in CSV)
--   original_inv_yyyymm         VARCHAR  (YYYYMM, e.g. '202604')
--   effective_inv_yyyymm        VARCHAR  (YYYYMM, e.g. '202605')
--
-- The CSV stores months as 'YYYY-MM'; we strip the dash so the column lines up
-- with mart_sqldb.inv_yyyymm (VARCHAR YYYYMM).  When the file does not exist
-- (fresh repo, no ledger entries) the macro returns a zero-row SELECT of the
-- same shape — safe at plan time without any conditional Python in the pipeline.

MODEL (
  name reporting_automation.stg_misship_ledger,
  kind FULL,
  dialect duckdb,
  description 'Mis-ship ledger (active rows only) — drives inv_yyyymm overwrite in mart_sqldb'
);

@misship_ledger_select()
