-- Mart model: fact_revenue_adjusted
-- Mis-ship-adjusted revenue, partitioned by report_period.  Replaces the
-- legacy `mart_sqldb` model: the materialised table IS main.fact_revenue_adjusted
-- (a concrete warehouse table - explicit user requirement, not a view).
--
-- Rebuild scope for a target report_period X is the union of:
--   (a) kept rows: fact_revenue rows with report_period=X whose invoice is
--       NOT marked as deferred-OUT of X (no ledger row with
--       origin_period=X AND deferred_to_period<>X matching on invoice/domain).
--   (b) deferred-in rows: fact_revenue rows from some other Y!=X whose ledger
--       row says origin_period=Y AND deferred_to_period=X.  These rows are
--       rewritten with report_period=X, misship_flag=1,
--       misship_source_period=Y.
--
-- Ledger join key: (UPPER(invoice_number), domain).  NULL domain on the
-- ledger matches every domain for that invoice (used when invoice numbers
-- are globally unique).  This mirrors the Phase 3 imperative adjusted.py.
--
-- Kind: INCREMENTAL_BY_TIME_RANGE on period_start (a DATE column derived
-- from report_period as CAST(report_period || '-01' AS DATE)).  This lets
-- SQLMesh rebuild any set of affected periods in one ctx.plan() call by
-- passing a contiguous date range covering all (origin, deferred_to)
-- periods - the orchestrator computes the range.

MODEL (
  name main.fact_revenue_adjusted,
  kind INCREMENTAL_BY_TIME_RANGE (
    time_column period_start
  ),
  dialect duckdb,
  description 'Misship-adjusted revenue (warehouse fact_revenue_adjusted table)'
);

WITH all_periods AS (
  -- Every report_period that could be a rebuild target:
  --   - report_periods with any rows in fact_revenue (for "kept" rows)
  --   - deferred_to_periods in the ledger (for "deferred-in" rows that may
  --     land in a period with no source rows of its own)
  SELECT DISTINCT report_period FROM main.fact_revenue
  UNION
  SELECT DISTINCT deferred_to_period AS report_period FROM main.stg_misship_ledger
  WHERE deferred_to_period IS NOT NULL
),

target AS (
  SELECT
    report_period AS target_period,
    CAST(report_period || '-01' AS DATE) AS period_start
  FROM all_periods
  WHERE CAST(report_period || '-01' AS DATE) BETWEEN @start_ds AND @end_ds
),

-- Kept rows: report_period=X AND no ledger row says invoice was deferred
-- OUT of X to some other period.
kept AS (
  SELECT
    t.target_period AS report_period,
    t.period_start,
    REPLACE(t.target_period, '-', '') AS inv_yyyymm,
    r.inv_date,
    r.ord_yyyymm,
    r.ord_date,
    r.end_cust,
    r.bill_to,
    r.name,
    r.cust_type,
    r.order_icoe,
    r.sales_order,
    r.icoe,
    r.customer_po,
    r.ord_type,
    r.invoice_number,
    r.pc,
    r.pg,
    r.item_group,
    r.item_number,
    r.pn_nohyphen,
    r.customer_item,
    r.qty_invoiced,
    r.ext_inv_val,
    r.ship_to,
    r.ship_to_cust,
    r.ship_to_country,
    r.ship_to_city,
    r.so_price,
    r.cost,
    r.ext_gm,
    r.ext_inv_val_original_currency,
    r.price_original_currency,
    r.std_cost_original_currency,
    r.ext_gm_original_currency,
    r.description,
    r.site,
    r.emt_supplier,
    r.emt_supplier2,
    r.emt_type,
    r.user_id,
    r.item_added,
    r.design_group,
    r.remarks,
    r.exch_rates,
    r.domain,
    r.currency_original,
    r.consol_sm_usd,
    r.dm_usd,
    r.dl,
    r.burden,
    r.landing,
    r.consol_cost,
    r.calc_consol_cost,
    r.calc_sm,
    r.diff_cost,
    r.tor_total,
    r.date_booked,
    r.source,
    r.oem_re,
    r.billto_cust_name_re,
    r.channel,
    r.country_re,
    r.wh_re,
    r.prod_series_re,
    r.item_cost_match_status,
    r.country_mapping_status,
    r.oem_mapping_status,
    r.item_cost_fx_rate,
    r.item_cost_fx_rate_status,
    r.item_cost_total_usd_unit,
    r.load_run_id,
    r.loaded_at,
    r.inv_yyyymm                       AS original_inv_yyyymm,
    0                                  AS misship_flag,
    CAST(NULL AS VARCHAR)              AS misship_source_period,
    CAST(NULL AS VARCHAR)              AS rebuild_run_id,
    CURRENT_TIMESTAMP                  AS rebuilt_at
  FROM target t
  JOIN main.fact_revenue r
    ON r.report_period = t.target_period
  WHERE NOT EXISTS (
    SELECT 1
    FROM main.stg_misship_ledger l
    WHERE l.origin_period = t.target_period
      AND l.deferred_to_period <> t.target_period
      AND UPPER(TRIM(CAST(r.invoice_number AS VARCHAR))) = l.invoice_number
      AND (l.domain IS NULL OR l.domain = UPPER(TRIM(CAST(r.domain AS VARCHAR))))
  )
),

-- Deferred-in rows: invoice originally in Y!=X, ledger defers it to X.
deferred_in AS (
  SELECT
    t.target_period AS report_period,
    t.period_start,
    REPLACE(t.target_period, '-', '') AS inv_yyyymm,
    r.inv_date,
    r.ord_yyyymm,
    r.ord_date,
    r.end_cust,
    r.bill_to,
    r.name,
    r.cust_type,
    r.order_icoe,
    r.sales_order,
    r.icoe,
    r.customer_po,
    r.ord_type,
    r.invoice_number,
    r.pc,
    r.pg,
    r.item_group,
    r.item_number,
    r.pn_nohyphen,
    r.customer_item,
    r.qty_invoiced,
    r.ext_inv_val,
    r.ship_to,
    r.ship_to_cust,
    r.ship_to_country,
    r.ship_to_city,
    r.so_price,
    r.cost,
    r.ext_gm,
    r.ext_inv_val_original_currency,
    r.price_original_currency,
    r.std_cost_original_currency,
    r.ext_gm_original_currency,
    r.description,
    r.site,
    r.emt_supplier,
    r.emt_supplier2,
    r.emt_type,
    r.user_id,
    r.item_added,
    r.design_group,
    r.remarks,
    r.exch_rates,
    r.domain,
    r.currency_original,
    r.consol_sm_usd,
    r.dm_usd,
    r.dl,
    r.burden,
    r.landing,
    r.consol_cost,
    r.calc_consol_cost,
    r.calc_sm,
    r.diff_cost,
    r.tor_total,
    r.date_booked,
    r.source,
    r.oem_re,
    r.billto_cust_name_re,
    r.channel,
    r.country_re,
    r.wh_re,
    r.prod_series_re,
    r.item_cost_match_status,
    r.country_mapping_status,
    r.oem_mapping_status,
    r.item_cost_fx_rate,
    r.item_cost_fx_rate_status,
    r.item_cost_total_usd_unit,
    r.load_run_id,
    r.loaded_at,
    r.inv_yyyymm                       AS original_inv_yyyymm,
    1                                  AS misship_flag,
    l.origin_period                    AS misship_source_period,
    CAST(NULL AS VARCHAR)              AS rebuild_run_id,
    CURRENT_TIMESTAMP                  AS rebuilt_at
  FROM target t
  JOIN main.stg_misship_ledger l
    ON l.deferred_to_period = t.target_period
   AND l.origin_period <> t.target_period
  JOIN main.fact_revenue r
    ON r.report_period = l.origin_period
   AND UPPER(TRIM(CAST(r.invoice_number AS VARCHAR))) = l.invoice_number
   AND (l.domain IS NULL OR l.domain = UPPER(TRIM(CAST(r.domain AS VARCHAR))))
)

SELECT * FROM kept
UNION ALL
SELECT * FROM deferred_in
