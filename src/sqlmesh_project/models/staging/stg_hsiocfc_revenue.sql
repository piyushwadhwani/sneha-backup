-- Staging model: HSIOCFC_REVENUE
-- Reads the raw HSIOCFC_REVENUE.xlsx file from raw_temp for the given month.
-- All columns are kept as-is (all_varchar=True prevents type coercion errors).
-- PC, PG and Item Group are preserved as raw strings for downstream enrichment.
--
-- Required env vars:
--   HSIOCFC_REVENUE_PATH  — absolute path to HSIOCFC_REVENUE.xlsx
--   EXCEL_DATA_SHEET      — sheet name (default: Sheet1)

MODEL (
  name reporting_automation.stg_hsiocfc_revenue,
  kind FULL,
  dialect duckdb,
  description 'Raw HSIOCFC_REVENUE staged with sanitised PC/PG/Item Group columns'
);

SELECT
  NULLIF(TRIM(CAST("INV_YYYYMM"                       AS VARCHAR)), '') AS inv_yyyymm,
  NULLIF(TRIM(CAST("Inv Date"                          AS VARCHAR)), '') AS inv_date,
  NULLIF(TRIM(CAST("ORD_YYYYMM"                        AS VARCHAR)), '') AS ord_yyyymm,
  NULLIF(TRIM(CAST("Ord Date"                          AS VARCHAR)), '') AS ord_date,
  NULLIF(TRIM(CAST("EndCust"                           AS VARCHAR)), '') AS end_cust,
  NULLIF(TRIM(CAST("Bill To"                           AS VARCHAR)), '') AS bill_to,
  NULLIF(TRIM(CAST("Customer Name"                     AS VARCHAR)), '') AS customer_name,
  NULLIF(TRIM(CAST("Cust Type"                         AS VARCHAR)), '') AS cust_type,
  NULLIF(TRIM(CAST("Order Line"                        AS VARCHAR)), '') AS order_line,
  NULLIF(TRIM(CAST("Sales Order"                       AS VARCHAR)), '') AS sales_order,
  NULLIF(TRIM(CAST("Line"                              AS VARCHAR)), '') AS line,
  NULLIF(TRIM(CAST("Customer PO"                       AS VARCHAR)), '') AS customer_po,
  NULLIF(TRIM(CAST("Ord_Type"                          AS VARCHAR)), '') AS ord_type,
  NULLIF(TRIM(CAST("Invoice Number"                    AS VARCHAR)), '') AS invoice_number,
  NULLIF(TRIM(CAST("PC"                                AS VARCHAR)), '') AS pc,
  NULLIF(TRIM(CAST("PG"                                AS VARCHAR)), '') AS pg,
  NULLIF(TRIM(CAST("Item Group"                        AS VARCHAR)), '') AS item_group,
  NULLIF(TRIM(CAST("Item Number"                       AS VARCHAR)), '') AS item_number,
  NULLIF(TRIM(CAST("PN_NoHyphen"                       AS VARCHAR)), '') AS pn_no_hyphen,
  NULLIF(TRIM(CAST("Customer Item"                     AS VARCHAR)), '') AS customer_item,
  NULLIF(TRIM(CAST("Qty Invoiced"                      AS VARCHAR)), '') AS qty_invoiced,
  NULLIF(TRIM(CAST("Ext Inv Val(USD)"                  AS VARCHAR)), '') AS ext_inv_val_usd,
  NULLIF(TRIM(CAST("ShipTo"                            AS VARCHAR)), '') AS ship_to,
  NULLIF(TRIM(CAST("ShipToCust"                        AS VARCHAR)), '') AS ship_to_cust,
  NULLIF(TRIM(CAST("Shipto Country"                    AS VARCHAR)), '') AS ship_to_country,
  NULLIF(TRIM(CAST("ShipTo City"                       AS VARCHAR)), '') AS ship_to_city,
  NULLIF(TRIM(CAST("Price(USD)"                        AS VARCHAR)), '') AS price_usd,
  NULLIF(TRIM(CAST("Std Cost(USD)"                     AS VARCHAR)), '') AS std_cost_usd,
  NULLIF(TRIM(CAST("EXT GM(USD)"                       AS VARCHAR)), '') AS ext_gm_usd,
  NULLIF(TRIM(CAST("Ext Inv Val(OriginalCurrency)"     AS VARCHAR)), '') AS ext_inv_val_orig,
  NULLIF(TRIM(CAST("Price(OriginalCurrency)"           AS VARCHAR)), '') AS price_orig,
  NULLIF(TRIM(CAST("Std Cost(OriginalCurrency)"        AS VARCHAR)), '') AS std_cost_orig,
  NULLIF(TRIM(CAST("EXT GM(OriginalCurrency)"          AS VARCHAR)), '') AS ext_gm_orig,
  NULLIF(TRIM(CAST("Description"                       AS VARCHAR)), '') AS description,
  NULLIF(TRIM(CAST("Site"                              AS VARCHAR)), '') AS site,
  NULLIF(TRIM(CAST("EMT Supplier"                      AS VARCHAR)), '') AS emt_supplier,
  NULLIF(TRIM(CAST("EMT_SUPPLIER2"                     AS VARCHAR)), '') AS emt_supplier2,
  NULLIF(TRIM(CAST("EMT Type"                          AS VARCHAR)), '') AS emt_type,
  NULLIF(TRIM(CAST("User ID"                           AS VARCHAR)), '') AS user_id,
  NULLIF(TRIM(CAST("Item Added"                        AS VARCHAR)), '') AS item_added,
  NULLIF(TRIM(CAST("Design Group"                      AS VARCHAR)), '') AS design_group,
  NULLIF(TRIM(CAST("Remarks"                           AS VARCHAR)), '') AS remarks,
  NULLIF(TRIM(CAST("Exch Rates"                        AS VARCHAR)), '') AS exch_rates,
  NULLIF(TRIM(CAST("Domain"                            AS VARCHAR)), '') AS domain,
  NULLIF(TRIM(CAST("Currency(Original)"               AS VARCHAR)), '') AS currency_original,
  'HSIOCFC_REVENUE'                                                       AS source_file
FROM read_xlsx(
  @HSIOCFC_REVENUE_PATH,
  header = True,
  sheet  = @EXCEL_DATA_SHEET,
  all_varchar = True
)
