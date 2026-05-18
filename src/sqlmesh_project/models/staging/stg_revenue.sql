-- Staging model: stg_revenue
-- Reads raw_revenue (a table registered into the warehouse by src/run_sqlmesh.py
-- from prepare_data.prepare()['revenue'] - already domain-concatenated and
-- snake_cased).  Casts types and applies the bill-to exclusion filter.
--
-- raw_revenue carries a `report_period` VARCHAR column on every row;
-- downstream marts use that as the partition key.

MODEL (
  name main.stg_revenue,
  kind FULL,
  dialect duckdb,
  description 'Staged revenue (typed) with Bill To exclusions applied'
);

WITH typed AS (
  SELECT
    report_period,
    TRY_CAST(inv_yyyymm AS INTEGER)                                      AS inv_yyyymm,
    NULLIF(TRIM(CAST(inv_date AS VARCHAR)),                       '')     AS inv_date,
    NULLIF(TRIM(CAST(ord_yyyymm AS VARCHAR)),                     '')     AS ord_yyyymm,
    NULLIF(TRIM(CAST(ord_date AS VARCHAR)),                       '')     AS ord_date,
    NULLIF(TRIM(CAST(endcust AS VARCHAR)),                        '')     AS end_cust,
    NULLIF(TRIM(CAST(bill_to AS VARCHAR)),                        '')     AS bill_to,
    NULLIF(TRIM(CAST(customer_name AS VARCHAR)),                  '')     AS customer_name,
    NULLIF(TRIM(CAST(cust_type AS VARCHAR)),                      '')     AS cust_type,
    NULLIF(TRIM(CAST(order_line AS VARCHAR)),                     '')     AS order_line,
    NULLIF(TRIM(CAST(sales_order AS VARCHAR)),                    '')     AS sales_order,
    NULLIF(TRIM(CAST(line AS VARCHAR)),                           '')     AS line,
    NULLIF(TRIM(CAST(customer_po AS VARCHAR)),                    '')     AS customer_po,
    NULLIF(TRIM(CAST(ord_type AS VARCHAR)),                       '')     AS ord_type,
    NULLIF(TRIM(CAST(invoice_number AS VARCHAR)),                 '')     AS invoice_number,
    NULLIF(TRIM(CAST(pc AS VARCHAR)),                             '')     AS pc,
    NULLIF(TRIM(CAST(pg AS VARCHAR)),                             '')     AS pg,
    NULLIF(TRIM(CAST(item_group AS VARCHAR)),                     '')     AS item_group,
    NULLIF(TRIM(CAST(item_number AS VARCHAR)),                    '')     AS item_number,
    NULLIF(TRIM(CAST(pn_nohyphen AS VARCHAR)),                    '')     AS pn_no_hyphen,
    NULLIF(TRIM(CAST(customer_item AS VARCHAR)),                  '')     AS customer_item,
    TRY_CAST(qty_invoiced AS DOUBLE)                                      AS qty_invoiced,
    TRY_CAST(ext_inv_val_usd AS DOUBLE)                                   AS ext_inv_val,
    NULLIF(TRIM(CAST(shipto AS VARCHAR)),                         '')     AS ship_to,
    NULLIF(TRIM(CAST(shiptocust AS VARCHAR)),                     '')     AS ship_to_cust,
    NULLIF(TRIM(CAST(shipto_country AS VARCHAR)),                 '')     AS ship_to_country,
    NULLIF(TRIM(CAST(shipto_city AS VARCHAR)),                    '')     AS ship_to_city,
    TRY_CAST(price_usd AS DOUBLE)                                         AS so_price,
    TRY_CAST(std_cost_usd AS DOUBLE)                                      AS cost,
    TRY_CAST(ext_gm_usd AS DOUBLE)                                        AS ext_gm,
    TRY_CAST(ext_inv_val_originalcurrency AS DOUBLE)                      AS ext_inv_val_original_currency,
    TRY_CAST(price_originalcurrency AS DOUBLE)                            AS price_original_currency,
    TRY_CAST(std_cost_originalcurrency AS DOUBLE)                         AS std_cost_original_currency,
    TRY_CAST(ext_gm_originalcurrency AS DOUBLE)                           AS ext_gm_original_currency,
    NULLIF(TRIM(CAST(description AS VARCHAR)),                    '')     AS description,
    NULLIF(TRIM(CAST(site AS VARCHAR)),                           '')     AS site,
    NULLIF(TRIM(CAST(emt_supplier AS VARCHAR)),                   '')     AS emt_supplier,
    NULLIF(TRIM(CAST(emt_supplier2 AS VARCHAR)),                  '')     AS emt_supplier2,
    NULLIF(TRIM(CAST(emt_type AS VARCHAR)),                       '')     AS emt_type,
    NULLIF(TRIM(CAST(user_id AS VARCHAR)),                        '')     AS user_id,
    NULLIF(TRIM(CAST(item_added AS VARCHAR)),                     '')     AS item_added,
    NULLIF(TRIM(CAST(design_group AS VARCHAR)),                   '')     AS design_group,
    NULLIF(TRIM(CAST(remarks AS VARCHAR)),                        '')     AS remarks,
    TRY_CAST(exch_rates AS DOUBLE)                                        AS exch_rates,
    NULLIF(TRIM(CAST(domain AS VARCHAR)),                         '')     AS domain,
    NULLIF(TRIM(CAST(currency_original AS VARCHAR)),              '')     AS currency_original
  FROM main.raw_revenue
  WHERE TRY_CAST(inv_yyyymm AS INTEGER) IS NOT NULL
)

SELECT r.*
FROM typed r
WHERE NOT EXISTS (
  SELECT 1
  FROM main.map_bill_to_exclude excl
  WHERE excl.bill_to_exclude = UPPER(TRIM(COALESCE(r.bill_to, '')))
    AND (excl.domain = '' OR excl.domain = UPPER(TRIM(COALESCE(r.domain, ''))))
)
