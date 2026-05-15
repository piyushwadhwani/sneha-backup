-- Mart model: mart_customer_con_monthly
--
-- Purpose: one row per (inv_yyyymm, end_cust) for Item Group = CON.
-- Produces the base aggregation used by mart_customer_con_bridge and
-- mart_customer_con_wide.
--
-- Source: reporting_automation.mart_sqldb (same table backing SQL DB 2026 and
-- curated_revenue). All bill_to exclusions and cost allocations already applied
-- upstream in mart_sqldb.
--
-- Percentages are computed from aggregated dollar totals — never averaged from
-- row-level percentages. Safe division returns NULL (not 0) when revenue = 0,
-- matching the Excel IFERROR → "" behaviour for percentage columns.
--
-- Note on customer universe: this model includes every (inv_yyyymm, end_cust)
-- pair present in mart_sqldb for item_group = 'CON'. Customers that appear in
-- some months but not others will have rows only for the months they invoiced.
-- The bridge and wide models handle missing periods via LEFT JOIN.
--
-- Note on end_cust normalisation: UPPER(TRIM()) is applied so that case variants
-- of the same customer are merged (e.g. 'Nvidia' vs 'NVIDIA'). Excel GETPIVOTDATA
-- is case-insensitive, so this matches its behaviour and prevents spurious splits.

MODEL (
  name    reporting_automation.mart_customer_con_monthly,
  kind    FULL,
  dialect duckdb,
  description 'Monthly CON revenue aggregated by invoice month and end customer'
);

SELECT
  inv_yyyymm,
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

FROM reporting_automation.mart_sqldb

WHERE item_group = 'CON'

GROUP BY
  inv_yyyymm,
  UPPER(TRIM(end_cust)),
  item_group
