-- Staging model: HSIOCFC_REVENUE
-- Reads the prepared HSIOCFC_REVENUE parquet (produced by prepare_data.py).
-- All columns already normalised by Polars; this model preserves them verbatim
-- for downstream enrichment.
--
-- Required variable: HSIOCFC_REVENUE_PATH

MODEL (
  name reporting_automation.stg_hsiocfc_revenue,
  kind FULL,
  dialect duckdb,
  description 'Raw HSIOCFC_REVENUE staged from prepared parquet'
);

SELECT
  NULLIF(TRIM(inv_yyyymm),       '') AS inv_yyyymm,
  NULLIF(TRIM(inv_date),         '') AS inv_date,
  NULLIF(TRIM(ord_yyyymm),       '') AS ord_yyyymm,
  NULLIF(TRIM(ord_date),         '') AS ord_date,
  NULLIF(TRIM(end_cust),         '') AS end_cust,
  NULLIF(TRIM(bill_to),          '') AS bill_to,
  NULLIF(TRIM(customer_name),    '') AS customer_name,
  NULLIF(TRIM(cust_type),        '') AS cust_type,
  NULLIF(TRIM(order_line),       '') AS order_line,
  NULLIF(TRIM(sales_order),      '') AS sales_order,
  NULLIF(TRIM(line),             '') AS line,
  NULLIF(TRIM(customer_po),      '') AS customer_po,
  NULLIF(TRIM(ord_type),         '') AS ord_type,
  NULLIF(TRIM(invoice_number),   '') AS invoice_number,
  NULLIF(TRIM(pc),               '') AS pc,
  NULLIF(TRIM(pg),               '') AS pg,
  NULLIF(TRIM(item_group),       '') AS item_group,
  NULLIF(TRIM(item_number),      '') AS item_number,
  NULLIF(TRIM(pn_no_hyphen),     '') AS pn_no_hyphen,
  NULLIF(TRIM(customer_item),    '') AS customer_item,
  NULLIF(TRIM(qty_invoiced),     '') AS qty_invoiced,
  NULLIF(TRIM(ext_inv_val_usd),  '') AS ext_inv_val_usd,
  NULLIF(TRIM(ship_to),          '') AS ship_to,
  NULLIF(TRIM(ship_to_cust),     '') AS ship_to_cust,
  NULLIF(TRIM(ship_to_country),  '') AS ship_to_country,
  NULLIF(TRIM(ship_to_city),     '') AS ship_to_city,
  NULLIF(TRIM(price_usd),        '') AS price_usd,
  NULLIF(TRIM(std_cost_usd),     '') AS std_cost_usd,
  NULLIF(TRIM(ext_gm_usd),       '') AS ext_gm_usd,
  NULLIF(TRIM(ext_inv_val_orig), '') AS ext_inv_val_orig,
  NULLIF(TRIM(price_orig),       '') AS price_orig,
  NULLIF(TRIM(std_cost_orig),    '') AS std_cost_orig,
  NULLIF(TRIM(ext_gm_orig),      '') AS ext_gm_orig,
  NULLIF(TRIM(description),      '') AS description,
  NULLIF(TRIM(site),             '') AS site,
  NULLIF(TRIM(emt_supplier),     '') AS emt_supplier,
  NULLIF(TRIM(emt_supplier2),    '') AS emt_supplier2,
  NULLIF(TRIM(emt_type),         '') AS emt_type,
  NULLIF(TRIM(user_id),          '') AS user_id,
  NULLIF(TRIM(item_added),       '') AS item_added,
  NULLIF(TRIM(design_group),     '') AS design_group,
  NULLIF(TRIM(remarks),          '') AS remarks,
  NULLIF(TRIM(exch_rates),       '') AS exch_rates,
  NULLIF(TRIM(domain),           '') AS domain,
  NULLIF(TRIM(currency_original),'') AS currency_original,
  'HSIOCFC_REVENUE'                  AS source_file
FROM read_parquet(@HSIOCFC_REVENUE_PATH)
