-- Mart model: curated_revenue
--
-- CSV-compatible SQL DB 2026 curated revenue table — 63 business columns in
-- CSV column order with their original (quoted) header names.
--
-- Phase 9 adaptation:
--   * Source was reporting_automation.mart_sqldb (the deferred mart) on a
--     per-month SQLMesh DB.  New source is main.fact_revenue_adjusted
--     (the warehouse partition store), filtered to the current @period.
--   * Kind was FULL on a per-month DB.  In the warehouse the table is
--     partitioned by report_period, so we materialise as a VIEW and let the
--     UI/exporter filter by report_period when needed.
--   * The renamed column headers are unchanged from origin/main — keeping
--     binary-compatible CSV exports.

MODEL (
  name main.curated_revenue,
  kind VIEW,
  dialect duckdb,
  description 'CSV-compatible SQL DB 2026 curated revenue (view over fact_revenue_adjusted)'
);

SELECT
  report_period,
  inv_yyyymm                    AS "INV_YYYYMM",
  inv_date                      AS "Inv Date",
  ord_yyyymm                    AS "ORD_YYYYMM",
  ord_date                      AS "Ord Date",
  end_cust                      AS "EndCust",
  bill_to                       AS "Bill To",
  name                          AS "Name",
  cust_type                     AS "Cust Type",
  order_icoe                    AS "Order ICOe",
  sales_order                   AS "Sales Order",
  icoe                          AS "ICOe",
  customer_po                   AS "Customer PO",
  ord_type                      AS "Ord_Type",
  invoice_number                AS "Invoice Number",
  pc                            AS "PC",
  pg                            AS "PG",
  item_group                    AS "Item Group",
  item_number                   AS "Item Number",
  pn_nohyphen                   AS "PN_NoHyphen",
  customer_item                 AS "Customer Item",
  qty_invoiced                  AS "Qty Invoiced",
  ext_inv_val                   AS "Ext Inv Val",
  ship_to                       AS "ShipTo",
  ship_to_cust                  AS "ShipToCust",
  ship_to_country               AS "Shipto Country",
  ship_to_city                  AS "ShipTo City",
  so_price                      AS "SO Price",
  cost                          AS "Cost",
  ext_gm                        AS "EXT GM",
  ext_inv_val_original_currency AS "Ext Inv Val(OriginalCurrency)",
  price_original_currency       AS "Price(OriginalCurrency)",
  std_cost_original_currency    AS "Std Cost(OriginalCurrency)",
  ext_gm_original_currency      AS "EXT GM(OriginalCurrency)",
  description                   AS "Description",
  site                          AS "Site",
  emt_supplier                  AS "EMT Supplier",
  emt_supplier2                 AS "EMT_SUPPLIER2",
  emt_type                      AS "EMT Type",
  user_id                       AS "User ID",
  item_added                    AS "Item Added",
  design_group                  AS "Design Group",
  remarks                       AS "Remarks",
  exch_rates                    AS "Exch Rates",
  domain                        AS "Domain",
  currency_original             AS "Currency(Original)",
  consol_sm_usd                 AS "Consol SM$",
  dm_usd                        AS "DM$",
  dl                            AS "DL",
  burden                        AS "Burden",
  landing                       AS "Landing",
  consol_cost                   AS "Consol. Cost",
  calc_consol_cost              AS "Calc Consol Cost",
  calc_sm                       AS "Calc SM",
  diff_cost                     AS "Diff Cost",
  tor_total                     AS "TOR Total",
  date_booked                   AS "Date Booked",
  source                        AS "Source",
  oem_re                        AS "OEM Re",
  billto_cust_name_re           AS "Billto Cust Name RE",
  channel                       AS "Channel",
  country_re                    AS "Country RE",
  wh_re                         AS "WH RE",
  prod_series_re                AS "Prod Series RE"
FROM main.fact_revenue_adjusted
