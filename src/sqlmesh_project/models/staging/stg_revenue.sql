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

MODEL (
  name main.stg_revenue,
  kind FULL,
  dialect duckdb,
  description 'Staged revenue (typed) with Bill To exclusions applied and PC/PG/Item Group mapping'
);

WITH raw AS (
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

    NULLIF(TRIM(CAST(pc AS VARCHAR)),                             '')     AS pc_raw,
    NULLIF(TRIM(CAST(pg AS VARCHAR)),                             '')     AS pg_raw,
    NULLIF(TRIM(CAST(item_group AS VARCHAR)),                     '')     AS item_group_raw,

    NULLIF(TRIM(CAST(item_number AS VARCHAR)),                    '')     AS item_number,
    NULLIF(TRIM(CAST(pn_nohyphen AS VARCHAR)),                    '')     AS pn_no_hyphen,
    NULLIF(TRIM(CAST(customer_item AS VARCHAR)),                  '')     AS customer_item,
    TRY_CAST(qty_invoiced AS DOUBLE)                                      AS qty_invoiced,
    TRY_CAST(ext_inv_val_usd AS DOUBLE)                                   AS ext_inv_val_qad_usd,
    NULLIF(TRIM(CAST(shipto AS VARCHAR)),                         '')     AS ship_to,
    NULLIF(TRIM(CAST(shiptocust AS VARCHAR)),                     '')     AS ship_to_cust,
    NULLIF(TRIM(CAST(shipto_country AS VARCHAR)),                 '')     AS ship_to_country,
    NULLIF(TRIM(CAST(shipto_city AS VARCHAR)),                    '')     AS ship_to_city,
    TRY_CAST(price_usd AS DOUBLE)                                         AS so_price_qad_usd,
    TRY_CAST(std_cost_usd AS DOUBLE)                                      AS cost_qad_usd,
    TRY_CAST(ext_gm_usd AS DOUBLE)                                        AS ext_gm_qad_usd,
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
    TRY_CAST(exch_rates AS DOUBLE)                                        AS exch_rates_raw,
    NULLIF(TRIM(CAST(domain AS VARCHAR)),                         '')     AS domain,
    NULLIF(TRIM(CAST(currency_original AS VARCHAR)),              '')     AS currency_original
  FROM main.raw_revenue
  WHERE TRY_CAST(inv_yyyymm AS INTEGER) IS NOT NULL
),

normalized AS (
  SELECT
    raw.*,

    CASE
      WHEN UPPER(TRIM(domain)) IN ('HSIOCHN', 'HSIOCFC')
        THEN UPPER(TRIM(item_group_raw))
      ELSE UPPER(TRIM(pc_raw))
    END AS pc_for_mapping

  FROM raw
),

mapped AS (
  SELECT
    n.*,

    n.pc_for_mapping AS pc,

    COALESCE(
      NULLIF(TRIM(CAST(m.pg_mapped AS VARCHAR)), ''),
      n.pg_raw
    ) AS pg,

    COALESCE(
      NULLIF(TRIM(CAST(m.item_group_mapped AS VARCHAR)), ''),
      n.item_group_raw
    ) AS item_group

  FROM normalized n
  LEFT JOIN main.item_group_mapping m
    ON UPPER(TRIM(CAST(n.pc_for_mapping AS VARCHAR))) = UPPER(TRIM(CAST(m.pc AS VARCHAR)))
)

SELECT r.*
FROM mapped r
WHERE NOT EXISTS (
  SELECT 1
  FROM main.map_bill_to_exclude excl
  WHERE excl.bill_to_exclude = UPPER(TRIM(COALESCE(r.bill_to, '')))
    AND (excl.domain = '' OR excl.domain = UPPER(TRIM(COALESCE(r.domain, ''))))
)



-- -- FX normalization (workbook 2026):
-- -- 1. USD rows must have exch_rates = 1 (QAD sometimes leaves it blank).
-- -- 2. Invoice/revenue USD = original-currency * exch_rates when both present.
-- --    Fall back to QAD-provided USD column when either input is missing.
-- fx_normalized AS (
--   SELECT
--     r.*,
--     CASE
--       WHEN UPPER(COALESCE(r.currency_original, '')) = 'USD'
--        AND (r.exch_rates_raw IS NULL OR r.exch_rates_raw = 0) THEN 1.0
--       ELSE r.exch_rates_raw
--     END AS exch_rates
--   FROM mapped r
-- ),

-- typed AS (
--   SELECT
--     f.* EXCLUDE (exch_rates_raw,
--                  ext_inv_val_qad_usd, so_price_qad_usd,
--                  cost_qad_usd, ext_gm_qad_usd),
--     COALESCE(
--       CASE WHEN f.ext_inv_val_original_currency IS NOT NULL
--             AND f.exch_rates IS NOT NULL
--            THEN f.ext_inv_val_original_currency * f.exch_rates END,
--       f.ext_inv_val_qad_usd
--     ) AS ext_inv_val,
--     COALESCE(
--       CASE WHEN f.price_original_currency IS NOT NULL
--             AND f.exch_rates IS NOT NULL
--            THEN f.price_original_currency * f.exch_rates END,
--       f.so_price_qad_usd
--     ) AS so_price,
--     COALESCE(
--       CASE WHEN f.std_cost_original_currency IS NOT NULL
--             AND f.exch_rates IS NOT NULL
--            THEN f.std_cost_original_currency * f.exch_rates END,
--       f.cost_qad_usd
--     ) AS cost,
--     COALESCE(
--       CASE WHEN f.ext_gm_original_currency IS NOT NULL
--             AND f.exch_rates IS NOT NULL
--            THEN f.ext_gm_original_currency * f.exch_rates END,
--       f.ext_gm_qad_usd
--     ) AS ext_gm
--   FROM fx_normalized f
-- ),

-- -- HSIOCHN / HSIOCFC item-group remap (mirrors main-branch stg_hsiochn_revenue
-- -- and stg_hsiocfc_revenue):
-- --   In these two domains QAD's `item_group` column actually carries the PC
-- --   product code.  Look it up in map_item_group (sourced from
-- --   ItemGroupMapping.xlsx) to derive the real PG + Item Group.  Rows whose
-- --   PC is missing from the mapping fall back to 'OTH' and are surfaced by
-- --   the validation_missing_item_group_mapping mart.
-- --   All other domains pass pc / pg / item_group through unchanged.
-- ig_remap AS (
--   SELECT
--     t.* EXCLUDE (pc, pg, item_group),
--     CASE
--       WHEN UPPER(TRIM(COALESCE(t.domain, ''))) IN ('HSIOCHN', 'HSIOCFC')
--         THEN t.item_group
--       ELSE t.pc
--     END                                                            AS pc,
--     CASE
--       WHEN UPPER(TRIM(COALESCE(t.domain, ''))) IN ('HSIOCHN', 'HSIOCFC')
--         THEN COALESCE(m.pg_mapped, t.pg)
--       ELSE t.pg
--     END                                                            AS pg,
--     CASE
--       WHEN UPPER(TRIM(COALESCE(t.domain, ''))) IN ('HSIOCHN', 'HSIOCFC')
--         THEN COALESCE(m.item_group_mapped, 'OTH')
--       ELSE t.item_group
--     END                                                            AS item_group
--   FROM typed t
--   LEFT JOIN main.map_item_group m
--     ON UPPER(TRIM(COALESCE(t.domain, ''))) IN ('HSIOCHN', 'HSIOCFC')
--    AND UPPER(TRIM(COALESCE(t.item_group, ''))) = UPPER(TRIM(COALESCE(m.pc, '')))
-- )
