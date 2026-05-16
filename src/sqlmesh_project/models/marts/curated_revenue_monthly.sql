-- Mart model: curated_revenue_monthly
-- YTD accumulated revenue with mis-ship deferrals applied.
--
-- Construction:
--   1. UNION the RAW mart_sqldb_original (current month) with prior-month raw
--      parquets resolved by @ytd_prior_months_union().  Both sides have the
--      same schema (no mis-ship columns).
--   2. LEFT JOIN the active mis-ship ledger by invoice_number (+ optional
--      domain).  Overwrite inv_yyyymm with the effective reporting month,
--      keep the QAD source month in original_inv_yyyymm, and flag deferred rows.
--
-- Resulting schema matches reporting_automation.mart_sqldb: every downstream
-- consumer can group by inv_yyyymm and trust it as the REPORTING month.
--
-- Re-running the same month is safe — mart_sqldb_original is always rebuilt
-- by SQLMesh and prior parquets are read-only.  A ledger edit (add/remove a
-- mis-ship entry) applied to a finalized prior month flows through here
-- automatically without re-finalization.

MODEL (
  name reporting_automation.curated_revenue_monthly,
  kind FULL,
  dialect duckdb,
  description 'YTD accumulated revenue (raw UNION + mis-ship ledger applied)'
);

WITH all_months_raw AS (
  SELECT * FROM reporting_automation.mart_sqldb_original
  UNION ALL
  @ytd_prior_months_union()
)
SELECT
  m.* REPLACE (
    COALESCE(l.effective_inv_yyyymm, m.inv_yyyymm) AS inv_yyyymm
  ),
  m.inv_yyyymm                                       AS original_inv_yyyymm,
  CASE WHEN l.invoice_number IS NOT NULL THEN 1 ELSE 0 END AS misship_flag
FROM all_months_raw m
LEFT JOIN reporting_automation.stg_misship_ledger l
  ON UPPER(TRIM(CAST(m.invoice_number AS VARCHAR))) = l.invoice_number
 AND (l.domain IS NULL OR l.domain = UPPER(TRIM(CAST(m.domain AS VARCHAR))))
