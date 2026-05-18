-- Mart model: fact_backlog
-- Per-period backlog mart, partitioned by report_period.
-- The materialised table IS main.fact_backlog (the warehouse partition store).
--
-- Kind: INCREMENTAL_BY_UNIQUE_KEY on (report_period, sales_order, line).
-- @period drives the source-row filter via raw_backlog.report_period.

MODEL (
  name main.fact_backlog,
  kind INCREMENTAL_BY_UNIQUE_KEY (
    unique_key (report_period, sales_order, line)
  ),
  dialect duckdb,
  description 'Per-period backlog mart (warehouse fact_backlog table)'
);

SELECT
  report_period,
  NULLIF(TRIM(CAST(order_line AS VARCHAR)), '')      AS order_line,
  NULLIF(TRIM(CAST(sales_order AS VARCHAR)), '')     AS sales_order,
  NULLIF(TRIM(CAST(line AS VARCHAR)), '')            AS line,
  NULLIF(TRIM(CAST(ord_type AS VARCHAR)), '')        AS ord_type,
  NULLIF(TRIM(CAST(due_yyyymm AS VARCHAR)), '')      AS due_yyyymm,
  NULLIF(TRIM(CAST(req_yyyymm AS VARCHAR)), '')      AS req_yyyymm,
  NULLIF(TRIM(CAST(ord_yyyymm AS VARCHAR)), '')      AS ord_yyyymm,
  NULLIF(TRIM(CAST(prom_yyyymm AS VARCHAR)), '')     AS prom_yyyymm,
  TRY_CAST(due_date AS DATE)                         AS due_date,
  TRY_CAST(reqd_date AS DATE)                        AS reqd_date,
  TRY_CAST(ord_date AS DATE)                         AS ord_date,
  TRY_CAST(promdate AS DATE)                         AS prom_date,
  NULLIF(TRIM(CAST(endcust AS VARCHAR)), '')         AS end_cust,
  NULLIF(TRIM(CAST(pc AS VARCHAR)), '')              AS pc,
  NULLIF(TRIM(CAST(pg AS VARCHAR)), '')              AS pg,
  NULLIF(TRIM(CAST(item_group AS VARCHAR)), '')      AS item_group,
  NULLIF(TRIM(CAST(item_number AS VARCHAR)), '')     AS item_number,
  NULLIF(TRIM(CAST(pn_nohyphen AS VARCHAR)), '')     AS pn_no_hyphen,
  NULLIF(TRIM(CAST(customer_item AS VARCHAR)), '')   AS customer_item,
  NULLIF(TRIM(CAST(bill_to AS VARCHAR)), '')         AS bill_to,
  NULLIF(TRIM(CAST(customer_name AS VARCHAR)), '')   AS customer_name,
  NULLIF(TRIM(CAST(cust_type AS VARCHAR)), '')       AS cust_type,
  TRY_CAST(backlog_qty AS BIGINT)                    AS backlog_qty,
  TRY_CAST(ext_backlog_val_usd AS DOUBLE)            AS ext_backlog_val_usd,
  NULLIF(TRIM(CAST(buyer_planner AS VARCHAR)), '')   AS buyer_planner,
  NULLIF(TRIM(CAST(purchase_order AS VARCHAR)), '')  AS purchase_order,
  NULLIF(TRIM(CAST(shipto AS VARCHAR)), '')          AS ship_to,
  NULLIF(TRIM(CAST(shiptocust AS VARCHAR)), '')      AS ship_to_cust,
  NULLIF(TRIM(CAST(shipto_cntry AS VARCHAR)), '')    AS ship_to_cntry,
  NULLIF(TRIM(CAST(city AS VARCHAR)), '')            AS city,
  TRY_CAST(price_usd AS DOUBLE)                      AS price_usd,
  TRY_CAST(std_cost_usd AS DOUBLE)                   AS std_cost_usd,
  TRY_CAST(ext_margin_usd AS DOUBLE)                 AS ext_margin_usd,
  TRY_CAST(ext_backlog_val_originalcurrency AS DOUBLE) AS ext_backlog_val_original,
  TRY_CAST(price_originalcurrency AS DOUBLE)         AS price_original,
  TRY_CAST(std_cost_originalcurrency AS DOUBLE)      AS std_cost_original,
  TRY_CAST(ext_margin_originalcurrency AS DOUBLE)    AS ext_margin_original,
  NULLIF(TRIM(CAST(description AS VARCHAR)), '')     AS description,
  NULLIF(TRIM(CAST(emt_supplier AS VARCHAR)), '')    AS emt_supplier,
  NULLIF(TRIM(CAST(emt_supplier2 AS VARCHAR)), '')   AS emt_supplier2,
  NULLIF(TRIM(CAST(emt_type AS VARCHAR)), '')        AS emt_type,
  NULLIF(TRIM(CAST(remarks AS VARCHAR)), '')         AS remarks,
  TRY_CAST(qty_ordered AS BIGINT)                    AS qty_ordered,
  TRY_CAST(quantity_shipped AS BIGINT)               AS quantity_shipped,
  TRY_CAST(qty_invoiced AS BIGINT)                   AS qty_invoiced,
  NULLIF(TRIM(CAST(entered_by AS VARCHAR)), '')      AS entered_by,
  NULLIF(TRIM(CAST(category AS VARCHAR)), '')        AS category,
  TRY_CAST(exch_rates AS DOUBLE)                     AS exch_rates,
  NULLIF(TRIM(CAST(domain AS VARCHAR)), '')          AS domain,
  NULLIF(TRIM(CAST(currency_original AS VARCHAR)), '') AS currency_original,
  CAST(NULL AS VARCHAR)                              AS load_run_id,
  CURRENT_TIMESTAMP                                  AS loaded_at
FROM main.raw_backlog
WHERE report_period = @period
