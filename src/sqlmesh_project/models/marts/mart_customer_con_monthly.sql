-- Mart model: mart_customer_con_monthly
--
-- Purpose: one row per (inv_yyyymm, end_cust) for Item Group = CON.
-- Produces the base aggregation used by mart_customer_con_bridge and
-- mart_customer_con_wide.
--
-- Phase 9 adaptation:
--   * Source was reporting_automation.mart_sqldb (per-month deferred mart).
--     New source is main.fact_revenue_adjusted, the warehouse partition store
--     that already has misship deferrals applied row-wise.
--   * No period filter — bridge/wide need access to current + 4 prior months,
--     so we expose every period.  The aggregation is cheap and the view
--     materialises lazily.
--   * end_cust normalisation (UPPER+TRIM) and safe-division semantics are
--     preserved verbatim from main.

MODEL (
  name    main.mart_customer_con_monthly,
  kind    VIEW,
  dialect duckdb,
  description 'Monthly CON revenue aggregated by invoice month and end customer'
);

SELECT
  TRY_CAST(inv_yyyymm AS INTEGER)                              AS inv_yyyymm,
  UPPER(TRIM(end_cust))                                        AS end_cust,
  item_group,

  -- Dollar aggregations
  SUM(ext_inv_val)    AS sp_ext_usd,
  SUM(consol_sm_usd)  AS consol_sm_dollar,
  SUM(dm_usd)         AS dm_dollar,

  -- Safe division: NULL when revenue = 0 (matches Excel IFERROR → "")
  CASE
    WHEN SUM(ext_inv_val) = 0 OR SUM(ext_inv_val) IS NULL THEN NULL
    ELSE SUM(consol_sm_usd) / SUM(ext_inv_val)
  END                                                          AS consol_sm_pct,

  CASE
    WHEN SUM(ext_inv_val) = 0 OR SUM(ext_inv_val) IS NULL THEN NULL
    ELSE SUM(dm_usd) / SUM(ext_inv_val)
  END                                                          AS dm_pct

FROM main.fact_revenue_adjusted

WHERE item_group = 'CON'

GROUP BY
  TRY_CAST(inv_yyyymm AS INTEGER),
  UPPER(TRIM(end_cust)),
  item_group
