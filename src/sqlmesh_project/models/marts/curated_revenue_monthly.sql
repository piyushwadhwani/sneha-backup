-- Mart model: curated_revenue_monthly
--
-- YTD accumulated revenue with mis-ship deferrals applied.
--
-- Phase 9 adaptation:
--   * Original built a UNION ALL of (current month mart_sqldb_original) +
--     (@ytd_prior_months_union() macro reading finalized parquets), then
--     LEFT JOINed the misship ledger to overwrite inv_yyyymm.
--   * In the warehouse, every prior period already lives in
--     main.fact_revenue_adjusted (with misship_flag, misship_source_period,
--     and the deferred inv_yyyymm baked in by fact_revenue_adjusted.sql).
--     So this model collapses to a simple range scan WHERE
--     report_period BETWEEN @ytd_start AND @period.
--   * Kind remains VIEW — the underlying fact table is the partition store,
--     and re-materialising YTD aggregates per period would just duplicate
--     it row-for-row.

MODEL (
  name main.curated_revenue_monthly,
  kind VIEW,
  dialect duckdb,
  description 'YTD accumulated revenue view over fact_revenue_adjusted (range-filtered)'
);

SELECT
  report_period,
  inv_yyyymm,
  inv_date,
  ord_yyyymm,
  ord_date,
  end_cust,
  bill_to,
  name,
  cust_type,
  order_icoe,
  sales_order,
  icoe,
  customer_po,
  ord_type,
  invoice_number,
  pc,
  pg,
  item_group,
  item_number,
  pn_nohyphen,
  customer_item,
  qty_invoiced,
  ext_inv_val,
  ship_to,
  ship_to_cust,
  ship_to_country,
  ship_to_city,
  so_price,
  cost,
  ext_gm,
  ext_inv_val_original_currency,
  price_original_currency,
  std_cost_original_currency,
  ext_gm_original_currency,
  description,
  site,
  emt_supplier,
  emt_supplier2,
  emt_type,
  user_id,
  item_added,
  design_group,
  remarks,
  exch_rates,
  domain,
  currency_original,
  consol_sm_usd,
  dm_usd,
  dl,
  burden,
  landing,
  consol_cost,
  calc_consol_cost,
  calc_sm,
  diff_cost,
  tor_total,
  date_booked,
  source,
  oem_re,
  billto_cust_name_re,
  channel,
  country_re,
  wh_re,
  prod_series_re,
  original_inv_yyyymm,
  misship_flag,
  misship_source_period
FROM main.fact_revenue_adjusted
WHERE report_period >= @ytd_start
  AND report_period <= @period
