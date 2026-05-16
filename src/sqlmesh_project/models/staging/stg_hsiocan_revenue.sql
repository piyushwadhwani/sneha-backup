-- Staging model: HSIOCHN_REVENUE
-- Reads the prepared HSIOCHN_REVENUE parquet (produced by prepare_data.py).
-- Identical column layout to stg_hsiocfc_revenue — same schema is intentional.
--
-- Path resolved via @prepared_path macro from report_month or PREPARED_DATA_DIR

MODEL (
  name reporting_automation.stg_hsiocan_revenue,
  kind FULL,
  dialect duckdb,
  description 'Raw HSIOCAN_REVENUE staged from prepared parquet'
);

WITH raw AS (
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
  'HSIOCAN_REVENUE'                  AS source_file
FROM read_parquet(@prepared_path('hsiocan_revenue.parquet'))
)

SELECT * FROM raw
WHERE inv_yyyymm IS NOT NULL
