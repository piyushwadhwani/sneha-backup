-- Mart model: mart_sqldb_original
-- Raw SQL DB 2026 mart — exactly as built from QAD source data.
-- `inv_yyyymm` here is always the QAD source month and is NEVER modified.
--
-- The deferred (mis-ship-adjusted) view lives at reporting_automation.mart_sqldb.
-- All downstream consumers should read mart_sqldb, not this model.
-- This raw model is preserved so:
--   1. Finalized parquets store an immutable raw snapshot per month.
--   2. The mis-ship ledger can be re-applied at every YTD assembly without
--      requiring prior months to be re-finalized.
--
-- Schema, business logic, and the 63 business columns are unchanged from the
-- prior `mart_sqldb` model. Audit columns follow the 63 business columns.

MODEL (
  name reporting_automation.mart_sqldb_original,
  kind FULL,
  dialect duckdb,
  description 'Raw SQL DB 2026 mart (no mis-ship deferrals applied) — partition source for YTD assembly'
);

WITH base AS (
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
    r.pc,
    r.pg,
    r.item_group,
    r.item_number,
    r.pn_no_hyphen,
    r.customer_item,
    TRY_CAST(r.qty_invoiced     AS DOUBLE) AS qty_invoiced,
    TRY_CAST(r.ext_inv_val_usd  AS DOUBLE) AS ext_inv_val,
    r.ship_to,
    r.ship_to_cust,
    r.ship_to_country,
    r.ship_to_city,
    TRY_CAST(r.price_usd        AS DOUBLE) AS so_price,
    TRY_CAST(r.std_cost_usd     AS DOUBLE) AS cost,
    TRY_CAST(r.ext_gm_usd       AS DOUBLE) AS ext_gm,
    TRY_CAST(r.ext_inv_val_orig AS DOUBLE) AS ext_inv_val_original_currency,
    TRY_CAST(r.price_orig       AS DOUBLE) AS price_original_currency,
    TRY_CAST(r.std_cost_orig    AS DOUBLE) AS std_cost_original_currency,
    TRY_CAST(r.ext_gm_orig      AS DOUBLE) AS ext_gm_original_currency,
    r.description,
    r.site,
    r.emt_supplier,
    r.emt_supplier2,
    r.emt_type,
    r.user_id,
    r.item_added,
    r.design_group,
    r.remarks,
    TRY_CAST(r.exch_rates       AS DOUBLE) AS exch_rates,
    r.domain,
    r.currency_original,
    -- normalised join keys (avoid repeated UPPER/TRIM in every join)
    UPPER(TRIM(r.emt_supplier2))   AS emt_supplier2_key,
    UPPER(TRIM(r.item_number))     AS item_number_key,
    UPPER(TRIM(r.end_cust))        AS end_cust_key,
    UPPER(TRIM(r.bill_to))         AS bill_to_key,
    UPPER(TRIM(r.ship_to_country)) AS ship_to_country_key,
    UPPER(TRIM(r.domain))          AS domain_key,
    UPPER(TRIM(r.site))            AS site_key
  FROM reporting_automation.stg_revenue r
),

-- Item-cost exact match candidate: best row per (domain, site, item_number)
ic_exact AS (
  SELECT
    domain,
    site,
    item_number,
    dm_usd_unit,
    dl_usd_unit,
    burden_usd_unit,
    landing_usd_unit,
    cost_total_usd_unit,
    item_cost_fx_rate,
    item_cost_fx_rate_status
  FROM reporting_automation.stg_item_cost
  WHERE item_cost_rank = 1
),

-- Item-cost fallback candidate: best row per (domain, item_number) — site-agnostic
ic_fallback AS (
  SELECT
    domain,
    item_number,
    dm_usd_unit,
    dl_usd_unit,
    burden_usd_unit,
    landing_usd_unit,
    cost_total_usd_unit,
    item_cost_fx_rate,
    item_cost_fx_rate_status
  FROM reporting_automation.stg_item_cost
  WHERE item_cost_domain_rank = 1
),

joined AS (
  SELECT
    b.*,
    -- Resolved item-cost unit values: exact match wins, fallback when site is missing
    COALESCE(ie.dm_usd_unit,          iff.dm_usd_unit)          AS ic_dm_usd_unit,
    COALESCE(ie.dl_usd_unit,          iff.dl_usd_unit)          AS ic_dl_usd_unit,
    COALESCE(ie.burden_usd_unit,      iff.burden_usd_unit)      AS ic_burden_usd_unit,
    COALESCE(ie.landing_usd_unit,     iff.landing_usd_unit)     AS ic_landing_usd_unit,
    COALESCE(ie.cost_total_usd_unit,  iff.cost_total_usd_unit)  AS ic_cost_total_usd_unit,
    COALESCE(ie.item_cost_fx_rate,    iff.item_cost_fx_rate)    AS ic_fx_rate,
    COALESCE(ie.item_cost_fx_rate_status, iff.item_cost_fx_rate_status) AS ic_fx_rate_status,
    CASE
      WHEN ie.item_number IS NOT NULL  THEN 'MATCHED_DOMAIN_SITE_ITEM'
      WHEN iff.item_number IS NOT NULL THEN 'MATCHED_DOMAIN_ITEM_FALLBACK'
      ELSE                                  'UNMAPPED_ITEM_COST'
    END AS item_cost_match_status,
    -- Excel DM-list lookup
    ic_old.consol_usd_dm_unit,
    ic_old.consol_usd_dl_unit,
    ic_old.consol_usd_burden_unit,
    ic_old.tor_landing_unit,
    ic_old.tor_total_unit,
    -- Other reporting lookups
    co.oem_re                        AS oem_re_lookup,
    bc.billto_cust_name_re           AS billto_lookup,
    cr.country_re                    AS country_re_lookup,
    wh.wh_re                         AS wh_re_lookup,
    cm.multiplier                    AS cost_multiplier,
    cmd.multiplier                   AS default_cost_multiplier
  FROM base b
  -- exact item-cost match: domain + site + item
  LEFT JOIN ic_exact ie
    ON b.domain_key        = ie.domain
   AND b.site_key          = ie.site
   AND b.item_number_key   = ie.item_number
  -- fallback item-cost match: domain + item (no site constraint)
  LEFT JOIN ic_fallback iff
    ON b.domain_key        = iff.domain
   AND b.item_number_key   = iff.item_number
  -- Excel lookup for DM$, DL, Burden, Landing, and TOR Total
  LEFT JOIN reporting_automation.map_item_cost ic_old
    ON b.emt_supplier2_key = ic_old.warehouse_code
   AND b.item_number_key   = ic_old.item_number
  LEFT JOIN reporting_automation.map_customer_oem co
    ON b.end_cust_key      = co.end_cust_key
  LEFT JOIN reporting_automation.map_billto_customer bc
    ON b.bill_to_key       = bc.bill_to_key
  LEFT JOIN reporting_automation.map_country_reporting cr
    ON b.ship_to_country_key = cr.ship_to_country_key
  LEFT JOIN reporting_automation.map_warehouse_reporting wh
    ON b.emt_supplier2_key = wh.emt_supplier2
  LEFT JOIN reporting_automation.map_cost_multiplier cm
    ON b.emt_supplier2_key = cm.emt_supplier2
  LEFT JOIN reporting_automation.map_cost_multiplier cmd
    ON cmd.emt_supplier2 = 'DEFAULT'
),

calc AS (
  SELECT
    j.*,
    -- Per-row cost components: unit cost (already USD) × qty
    COALESCE(j.consol_usd_dm_unit,      0.0) * COALESCE(j.qty_invoiced, 0.0) AS dm_usd,
    COALESCE(j.consol_usd_dl_unit,      0.0) * COALESCE(j.qty_invoiced, 0.0) AS dl,
    COALESCE(j.consol_usd_burden_unit,  0.0) * COALESCE(j.qty_invoiced, 0.0) AS burden,
    COALESCE(j.tor_landing_unit,        0.0) * COALESCE(j.qty_invoiced, 0.0) AS landing,
    COALESCE(j.tor_total_unit,      0.0) * COALESCE(j.qty_invoiced, 0.0) AS tor_total
  FROM joined j
),

final AS (
  SELECT
    c.*,
    CASE
      WHEN c.domain IN ('HSIOCHN', 'HSIOCFC') THEN c.ext_gm
      ELSE c.ext_inv_val - (
        (c.ext_inv_val - c.ext_gm)
        * COALESCE(c.cost_multiplier, c.default_cost_multiplier, 0.900408)
      )
    END                                                        AS consol_sm_usd,
    c.dm_usd + c.dl + c.burden + c.landing                     AS calc_consol_cost
  FROM calc c
)

SELECT
  -- ── 63 SQL DB 2026 business columns (Excel column order) ──────────────────

  -- 1-4  Period / date
  inv_yyyymm,
  inv_date,
  ord_yyyymm,
  ord_date,

  -- 5-8  Customer identification
  end_cust,
  bill_to,
  customer_name                                    AS name,
  cust_type,

  -- 9-13  Order references
  order_line                                       AS order_icoe,
  sales_order,
  line                                             AS icoe,
  customer_po,
  ord_type,

  -- 14    Invoice
  invoice_number,

  -- 15-20  Product
  pc,
  pg,
  item_group,
  item_number,
  pn_no_hyphen                                     AS pn_nohyphen,
  customer_item,

  -- 21-22  Quantity / value (USD)
  qty_invoiced,
  ext_inv_val,

  -- 23-26  Ship-to
  ship_to,
  ship_to_cust,
  ship_to_country,
  ship_to_city,

  -- 27-33  Pricing / cost (USD + original currency)
  so_price,
  cost,
  ext_gm,
  ext_inv_val_original_currency,
  price_original_currency,
  std_cost_original_currency,
  ext_gm_original_currency,

  -- 34-43  Item / supplier metadata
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

  -- 44-45  Domain / currency
  domain,
  currency_original,

  -- 46-55  Consol SM / cost breakdown
  consol_sm_usd,
  dm_usd,
  dl,
  burden,
  landing,
  ext_inv_val - consol_sm_usd                      AS consol_cost,
  calc_consol_cost,
  -- Excel SQL DB 2026 behaviour: Calc SM is meaningful only when the item
  -- has allocatable cost components (DM/DL/Burden/Landing/TOR via the
  -- DM-list lookup).  When tor_total = 0 (item absent from DM-list or all
  -- unit costs are zero), the Excel macro leaves Calc SM as 0 rather than
  -- computing ext_inv_val − 0 = ext_inv_val.
  CASE
    WHEN tor_total = 0 AND dm_usd = 0 THEN 0.0
    ELSE ext_inv_val - calc_consol_cost
  END                                               AS calc_sm,
  calc_consol_cost - (ext_inv_val - consol_sm_usd) AS diff_cost,
  tor_total,

  -- 56    Date booked (= ORD_YYYYMM per Excel formula)
  ord_yyyymm                                       AS date_booked,

  -- 57    Source classification
  CASE
    WHEN ord_type = 'V'              THEN 'VMI'
    WHEN inv_yyyymm = TRY_CAST(ord_yyyymm AS INTEGER) THEN 'B&B'
    ELSE                                  'Backlog'
  END                                              AS source,

  -- 58    OEM RE
  CASE
    WHEN TRIM(end_cust) = 'Disti' AND cust_type = 'DIS'  THEN 'Distribution'
    WHEN TRIM(end_cust) = 'Disti' AND cust_type <> 'DIS' THEN 'OTHER OEM'
    ELSE COALESCE(oem_re_lookup, 'OTHER OEM')
  END                                              AS oem_re,

  -- 59    Bill-to customer name RE (with cust_type fallback)
  COALESCE(
    billto_lookup,
    CASE
      WHEN cust_type = 'OEM' THEN 'OTHER OEM'
      WHEN cust_type = 'DIS' THEN 'OTHER DISTI'
      WHEN cust_type = 'ICO' THEN 'OTHER INTRA'
      ELSE                        'OTHER OEM'
    END
  )                                                AS billto_cust_name_re,

  -- 60    Channel
  CASE
    WHEN cust_type = 'DIS' THEN 'DIS'
    WHEN cust_type = 'ICO' THEN 'ICO'
    ELSE                        'OEM'
  END                                              AS channel,

  -- 61    Country RE
  country_re_lookup                                AS country_re,

  -- 62    Warehouse RE
  wh_re_lookup                                     AS wh_re,

  -- 63    Product series RE
  CASE
    WHEN TRIM(pg) = 'XFP,XFP+' THEN 'XFP'
    ELSE TRIM(pg)
  END                                              AS prod_series_re,

  -- ── Audit columns (after the 63 business columns) ─────────────────────────
  CASE
    WHEN tor_total_unit IS NOT NULL THEN 'MATCHED_WAREHOUSE_ITEM'
    ELSE                                'UNMAPPED_ITEM_COST'
  END                                              AS item_cost_match_status,

  CASE
    WHEN country_re_lookup IS NULL THEN 'UNMAPPED'
    ELSE                                'MAPPED'
  END                                              AS country_mapping_status,

  CASE
    WHEN oem_re_lookup IS NULL
     AND TRIM(end_cust) NOT IN ('Disti', '')
    THEN 'FALLBACK'
    ELSE 'MAPPED'
  END                                              AS oem_mapping_status,

  ic_fx_rate                                       AS item_cost_fx_rate,
  ic_fx_rate_status                                AS item_cost_fx_rate_status,
  ic_cost_total_usd_unit                           AS item_cost_total_usd_unit

FROM final
