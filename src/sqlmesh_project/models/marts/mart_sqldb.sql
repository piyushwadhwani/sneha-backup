-- Mart model: mart_sqldb
-- Mis-ship-adjusted SQL DB 2026 mart.  Built from mart_sqldb_original by
-- LEFT JOINing the active mis-ship ledger and overwriting `inv_yyyymm` with
-- the effective reporting month for any matched invoice.
--
-- Schema contract — guaranteed for ALL downstream consumers:
--   * inv_yyyymm           = the REPORTING month (what month this row belongs to).
--                            For non-deferred invoices this equals the QAD source
--                            month; for deferred invoices it is the effective month
--                            from the ledger.
--   * original_inv_yyyymm  = the QAD source month, always (NEVER modified).
--                            Use this for QAD reconciliation only.
--   * misship_flag         = 1 when the invoice was deferred, 0 otherwise.
--
-- A row is mis-ship if inv_yyyymm != original_inv_yyyymm.
--
-- Cost columns (DM$, DL, Burden, Landing, TOR Total) and revenue (ext_inv_val)
-- are NOT modified — they were computed against the original-month item-cost
-- snapshot in mart_sqldb_original and travel with the row to the effective month.
--
-- The ledger join uses (invoice_number, domain).  When a ledger row has a
-- NULL domain it matches every domain for that invoice (used when invoice
-- numbers are globally unique).  The master ledger parquet is built by
-- misship_service.build_master_ledger() from monthly raw uploads, with
-- latest-month-wins dedupe on (invoice_number, domain).

MODEL (
  name reporting_automation.mart_sqldb,
  kind FULL,
  dialect duckdb,
  description 'SQL DB 2026 mart with mis-ship deferrals applied — primary downstream surface'
);

SELECT
  m.* REPLACE (
    COALESCE(l.effective_inv_yyyymm, m.inv_yyyymm) AS inv_yyyymm
  ),
  m.inv_yyyymm                                       AS original_inv_yyyymm,
  CASE WHEN l.invoice_number IS NOT NULL THEN 1 ELSE 0 END AS misship_flag
FROM reporting_automation.mart_sqldb_original m
LEFT JOIN reporting_automation.stg_misship_ledger l
  ON UPPER(TRIM(CAST(m.invoice_number AS VARCHAR))) = l.invoice_number
 AND (l.domain IS NULL OR l.domain = UPPER(TRIM(CAST(m.domain AS VARCHAR))))
