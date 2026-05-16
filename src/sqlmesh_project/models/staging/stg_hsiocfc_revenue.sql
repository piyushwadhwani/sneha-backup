-- Staging model: HSIOCFC_REVENUE
-- Reads the prepared HSIOCFC_REVENUE parquet (produced by prepare_data.py).
-- All columns already normalised by Polars; this model preserves them verbatim
-- for downstream enrichment.
--
-- Path resolved via @prepared_path macro from report_month or PREPARED_DATA_DIR

MODEL (
  name reporting_automation.stg_hsiocfc_revenue,
  kind FULL,
  dialect duckdb,
  description 'Raw HSIOCFC_REVENUE staged from prepared parquet'
);

WITH raw_revenue AS (
SELECT
  TRY_CAST(inv_yyyymm AS INTEGER)                              AS inv_yyyymm,
  NULLIF(TRIM(CAST(inv_date AS VARCHAR)),                    '') AS inv_date,
  NULLIF(TRIM(CAST(ord_yyyymm AS VARCHAR)),                  '') AS ord_yyyymm,
  NULLIF(TRIM(CAST(ord_date AS VARCHAR)),                    '') AS ord_date,
  NULLIF(TRIM(CAST(endcust AS VARCHAR)),                     '') AS end_cust,
  NULLIF(TRIM(CAST(bill_to AS VARCHAR)),                     '') AS bill_to,
  NULLIF(TRIM(CAST(customer_name AS VARCHAR)),               '') AS customer_name,
  NULLIF(TRIM(CAST(cust_type AS VARCHAR)),                   '') AS cust_type,
  NULLIF(TRIM(CAST(order_line AS VARCHAR)),                  '') AS order_line,
  NULLIF(TRIM(CAST(sales_order AS VARCHAR)),                 '') AS sales_order,
  NULLIF(TRIM(CAST(line AS VARCHAR)),                        '') AS line,
  NULLIF(TRIM(CAST(customer_po AS VARCHAR)),                 '') AS customer_po,
  NULLIF(TRIM(CAST(ord_type AS VARCHAR)),                    '') AS ord_type,
  NULLIF(TRIM(CAST(invoice_number AS VARCHAR)),              '') AS invoice_number,
  NULLIF(TRIM(CAST(pc AS VARCHAR)),                          '') AS pc,
  NULLIF(TRIM(CAST(pg AS VARCHAR)),                          '') AS pg,
  NULLIF(TRIM(CAST(item_group AS VARCHAR)),                  '') AS item_group,
  NULLIF(TRIM(CAST(item_number AS VARCHAR)),                 '') AS item_number,
  NULLIF(TRIM(CAST(pn_nohyphen AS VARCHAR)),                 '') AS pn_no_hyphen,
  NULLIF(TRIM(CAST(customer_item AS VARCHAR)),               '') AS customer_item,
  NULLIF(TRIM(CAST(qty_invoiced AS VARCHAR)),                '') AS qty_invoiced,
  NULLIF(TRIM(CAST(ext_inv_val_usd AS VARCHAR)),             '') AS ext_inv_val_usd,
  NULLIF(TRIM(CAST(shipto AS VARCHAR)),                      '') AS ship_to,
  NULLIF(TRIM(CAST(shiptocust AS VARCHAR)),                  '') AS ship_to_cust,
  NULLIF(TRIM(CAST(shipto_country AS VARCHAR)),              '') AS ship_to_country,
  NULLIF(TRIM(CAST(shipto_city AS VARCHAR)),                 '') AS ship_to_city,
  NULLIF(TRIM(CAST(price_usd AS VARCHAR)),                   '') AS price_usd,
  NULLIF(TRIM(CAST(std_cost_usd AS VARCHAR)),                '') AS std_cost_usd,
  NULLIF(TRIM(CAST(ext_gm_usd AS VARCHAR)),                  '') AS ext_gm_usd,
  NULLIF(TRIM(CAST(ext_inv_val_originalcurrency AS VARCHAR)), '') AS ext_inv_val_orig,
  NULLIF(TRIM(CAST(price_originalcurrency AS VARCHAR)),       '') AS price_orig,
  NULLIF(TRIM(CAST(std_cost_originalcurrency AS VARCHAR)),    '') AS std_cost_orig,
  NULLIF(TRIM(CAST(ext_gm_originalcurrency AS VARCHAR)),      '') AS ext_gm_orig,
  NULLIF(TRIM(CAST(description AS VARCHAR)),                 '') AS description,
  NULLIF(TRIM(CAST(site AS VARCHAR)),                        '') AS site,
  NULLIF(TRIM(CAST(emt_supplier AS VARCHAR)),                '') AS emt_supplier,
  NULLIF(TRIM(CAST(emt_supplier2 AS VARCHAR)),               '') AS emt_supplier2,
  NULLIF(TRIM(CAST(emt_type AS VARCHAR)),                    '') AS emt_type,
  NULLIF(TRIM(CAST(user_id AS VARCHAR)),                     '') AS user_id,
  NULLIF(TRIM(CAST(item_added AS VARCHAR)),                  '') AS item_added,
  NULLIF(TRIM(CAST(design_group AS VARCHAR)),                '') AS design_group,
  NULLIF(TRIM(CAST(remarks AS VARCHAR)),                     '') AS remarks,
  NULLIF(TRIM(CAST(exch_rates AS VARCHAR)),                  '') AS exch_rates,
  NULLIF(TRIM(CAST(domain AS VARCHAR)),                      '') AS domain,
  NULLIF(TRIM(CAST(currency_original AS VARCHAR)),           '') AS currency_original,
  'HSIOCFC_REVENUE'                  AS source_file
FROM read_parquet(@prepared_path('hsiocfc_revenue.parquet'))
)

SELECT
  r.inv_yyyymm,
  r.inv_date,
  r.ord_yyyymm,
  r.ord_date,
  r.end_cust,
  r.bill_to,
  r.customer_name,
  r.cust_type,
  r.order_line,
  r.sales_order,
  r.line,
  r.customer_po,
  r.ord_type,
  r.invoice_number,
  r.item_group AS pc,
  COALESCE(m.pg_mapped, r.pg) AS pg,
  COALESCE(m.item_group_mapped, 'OTH') AS item_group,
  r.item_number,
  r.pn_no_hyphen,
  r.customer_item,
  r.qty_invoiced,
  r.ext_inv_val_usd,
  r.ship_to,
  r.ship_to_cust,
  r.ship_to_country,
  r.ship_to_city,
  r.price_usd,
  r.std_cost_usd,
  r.ext_gm_usd,
  r.ext_inv_val_orig,
  r.price_orig,
  r.std_cost_orig,
  r.ext_gm_orig,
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
  r.source_file
FROM raw_revenue r
LEFT JOIN reporting_automation.map_item_group m
  ON UPPER(TRIM(r.item_group)) = UPPER(TRIM(m.pc))
WHERE r.inv_yyyymm IS NOT NULL;
