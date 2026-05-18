-- Mart model: fact_revenue
-- Per-period revenue mart, partitioned by report_period (VARCHAR 'YYYY-MM').
-- Replaces the legacy `mart_sqldb_original` model: the materialised table IS
-- main.fact_revenue (the warehouse partition store).
--
-- Kind: INCREMENTAL_BY_UNIQUE_KEY on (report_period, invoice_number, line).
-- SQLMesh handles same-period reload by DELETE+INSERT on the key tuple.
-- The @period variable drives the source-row filter via stg_revenue.report_period.
--
-- Column 1 is `report_period` (the partition key); the remaining 63 + audit
-- columns mirror the legacy SQL DB 2026 mart shape (see warehouse._FACT_REVENUE_COLUMNS).

MODEL (
  name main.fact_revenue,
  kind INCREMENTAL_BY_UNIQUE_KEY (
    unique_key (report_period, invoice_number, icoe)
  ),
  dialect duckdb,
  description 'Per-period revenue mart (warehouse fact_revenue table)'
);

WITH base AS (
  SELECT
    r.report_period,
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
    r.qty_invoiced,
    r.ext_inv_val,
    r.ship_to,
    r.ship_to_cust,
    r.ship_to_country,
    r.ship_to_city,
    r.so_price,
    r.cost,
    r.ext_gm,
    r.ext_inv_val_original_currency,
    r.price_original_currency,
    r.std_cost_original_currency,
    r.ext_gm_original_currency,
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
    UPPER(TRIM(r.emt_supplier2))   AS emt_supplier2_key,
    UPPER(TRIM(r.item_number))     AS item_number_key,
    UPPER(TRIM(r.end_cust))        AS end_cust_key,
    UPPER(TRIM(r.bill_to))         AS bill_to_key,
    UPPER(TRIM(r.ship_to_country)) AS ship_to_country_key,
    UPPER(TRIM(r.domain))          AS domain_key,
    UPPER(TRIM(r.site))            AS site_key,
    -- Item-cost source-domain mapping (workbook 2026): drive item-cost
    -- joins off EMT_SUPPLIER2, NOT off the sales domain.  FOC rows must
    -- pick up HSIOCFC costs, ASCA/SZ -> HSIOCHN, IND -> HSIOIN, VIE/VN -> HSIOVTNM.
    CASE
      WHEN UPPER(TRIM(r.emt_supplier2)) IN ('ASCA', 'SZ')        THEN 'HSIOCHN'
      WHEN UPPER(TRIM(r.emt_supplier2)) =  'FOC'                  THEN 'HSIOCFC'
      WHEN UPPER(TRIM(r.emt_supplier2)) =  'IND'                  THEN 'HSIOIN'
      WHEN UPPER(TRIM(r.emt_supplier2)) IN ('VIE', 'VN')          THEN 'HSIOVTNM'
      ELSE 'UNKNOWN'
    END  AS item_cost_domain,
    CASE
      WHEN UPPER(TRIM(r.emt_supplier2)) IN ('ASCA', 'SZ')        THEN 'SZ'
      WHEN UPPER(TRIM(r.emt_supplier2)) =  'FOC'                  THEN 'FC'
      WHEN UPPER(TRIM(r.emt_supplier2)) =  'IND'                  THEN 'BLR'
      WHEN UPPER(TRIM(r.emt_supplier2)) IN ('VIE', 'VN')          THEN 'VTNM'
      ELSE 'UNKNOWN'
    END                            AS item_cost_site
  FROM main.stg_revenue r
  WHERE r.report_period = @period
),

ic_exact AS (
  SELECT
    domain, site, item_number,
    dm_usd_unit, dl_usd_unit, burden_usd_unit,
    landing_usd_unit, cost_total_usd_unit, tor_total_usd_unit,
    item_cost_fx_rate, item_cost_fx_rate_status
  FROM main.stg_item_cost WHERE item_cost_rank = 1
),

ic_fallback AS (
  SELECT
    domain, item_number,
    dm_usd_unit, dl_usd_unit, burden_usd_unit,
    landing_usd_unit, cost_total_usd_unit, tor_total_usd_unit,
    item_cost_fx_rate, item_cost_fx_rate_status
  FROM main.stg_item_cost WHERE item_cost_domain_rank = 1
),

joined AS (
  SELECT
    b.*,
    COALESCE(ie.dm_usd_unit,          iff.dm_usd_unit)          AS ic_dm_usd_unit,
    COALESCE(ie.dl_usd_unit,          iff.dl_usd_unit)          AS ic_dl_usd_unit,
    COALESCE(ie.burden_usd_unit,      iff.burden_usd_unit)      AS ic_burden_usd_unit,
    COALESCE(ie.landing_usd_unit,     iff.landing_usd_unit)     AS ic_landing_usd_unit,
    COALESCE(ie.tor_total_usd_unit,   iff.tor_total_usd_unit)   AS ic_tor_total_usd_unit,
    COALESCE(ie.cost_total_usd_unit,  iff.cost_total_usd_unit)  AS ic_cost_total_usd_unit,
    COALESCE(ie.item_cost_fx_rate,    iff.item_cost_fx_rate)    AS ic_fx_rate,
    COALESCE(ie.item_cost_fx_rate_status, iff.item_cost_fx_rate_status) AS ic_fx_rate_status,
    ic_old.consol_usd_dm_unit,
    ic_old.consol_usd_dl_unit,
    ic_old.consol_usd_burden_unit,
    ic_old.tor_landing_unit,
    ic_old.tor_total_unit,
    co.oem_re                        AS oem_re_lookup,
    bc.billto_cust_name_re           AS billto_lookup,
    cr.country_re                    AS country_re_lookup,
    wh.wh_re                         AS wh_re_lookup,
    cm.multiplier                    AS cost_multiplier,
    cmd.multiplier                   AS default_cost_multiplier
  FROM base b
  LEFT JOIN ic_exact ie
    ON b.item_cost_source_domain = ie.domain
   AND b.site_key                = ie.site
   AND b.item_number_key         = ie.item_number
  LEFT JOIN ic_fallback iff
    ON b.item_cost_source_domain = iff.domain
   AND b.item_number_key         = iff.item_number
  LEFT JOIN main.map_item_cost ic_old
    ON b.emt_supplier2_key = ic_old.warehouse_code
   AND b.item_number_key   = ic_old.item_number
  LEFT JOIN main.map_customer_oem co
    ON b.end_cust_key = co.end_cust_key
  LEFT JOIN main.map_billto_customer bc
    ON b.bill_to_key = bc.bill_to_key
  LEFT JOIN main.map_country_reporting cr
    ON b.ship_to_country_key = cr.ship_to_country_key
  LEFT JOIN main.map_warehouse_reporting wh
    ON b.emt_supplier2_key = wh.emt_supplier2
  LEFT JOIN main.map_cost_multiplier cm
    ON b.emt_supplier2_key = cm.emt_supplier2
  LEFT JOIN main.map_cost_multiplier cmd
    ON cmd.emt_supplier2 = 'DEFAULT'
),

calc AS (
  -- SQL DB 2026 row-level cost columns.  Prefer NEW stg_item_cost values
  -- (which apply workbook FX + DM/DL/Burden/Landing formulas); fall back to
  -- legacy map_item_cost values only when no item-cost row was matched.
  SELECT
    j.*,
    COALESCE(j.ic_dm_usd_unit,        j.consol_usd_dm_unit,     0.0)
      * COALESCE(j.qty_invoiced, 0.0)                          AS dm_usd,
    COALESCE(j.ic_dl_usd_unit,        j.consol_usd_dl_unit,     0.0)
      * COALESCE(j.qty_invoiced, 0.0)                          AS dl,
    COALESCE(j.ic_burden_usd_unit,    j.consol_usd_burden_unit, 0.0)
      * COALESCE(j.qty_invoiced, 0.0)                          AS burden,
    COALESCE(j.ic_landing_usd_unit,   j.tor_landing_unit,       0.0)
      * COALESCE(j.qty_invoiced, 0.0)                          AS landing,
    COALESCE(j.ic_tor_total_usd_unit, j.tor_total_unit,         0.0)
      * COALESCE(j.qty_invoiced, 0.0)                          AS tor_total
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
  report_period,
  CAST(inv_yyyymm AS VARCHAR)                        AS inv_yyyymm,
  TRY_CAST(inv_date AS DATE)                         AS inv_date,
  ord_yyyymm,
  TRY_CAST(ord_date AS DATE)                         AS ord_date,
  end_cust,
  bill_to,
  customer_name                                      AS name,
  cust_type,
  order_line                                         AS order_icoe,
  sales_order,
  line                                               AS icoe,
  customer_po,
  ord_type,
  invoice_number,
  pc,
  pg,
  item_group,
  item_number,
  pn_no_hyphen                                       AS pn_nohyphen,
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
  ext_inv_val - consol_sm_usd                        AS consol_cost,
  calc_consol_cost,
  CASE
    WHEN tor_total = 0 AND dm_usd = 0 THEN 0.0
    ELSE ext_inv_val - calc_consol_cost
  END                                                AS calc_sm,
  calc_consol_cost - (ext_inv_val - consol_sm_usd)   AS diff_cost,
  tor_total,
  ord_yyyymm                                         AS date_booked,
  CASE
    WHEN ord_type = 'V' THEN 'VMI'
    WHEN inv_yyyymm = TRY_CAST(ord_yyyymm AS INTEGER) THEN 'B&B'
    ELSE 'Backlog'
  END                                                AS source,
  CASE
    WHEN TRIM(end_cust) = 'Disti' AND cust_type = 'DIS'  THEN 'Distribution'
    WHEN TRIM(end_cust) = 'Disti' AND cust_type <> 'DIS' THEN 'OTHER OEM'
    ELSE COALESCE(oem_re_lookup, 'OTHER OEM')
  END                                                AS oem_re,
  COALESCE(
    billto_lookup,
    CASE
      WHEN cust_type = 'OEM' THEN 'OTHER OEM'
      WHEN cust_type = 'DIS' THEN 'OTHER DISTI'
      WHEN cust_type = 'ICO' THEN 'OTHER INTRA'
      ELSE 'OTHER OEM'
    END
  )                                                  AS billto_cust_name_re,
  CASE
    WHEN cust_type = 'DIS' THEN 'DIS'
    WHEN cust_type = 'ICO' THEN 'ICO'
    ELSE 'OEM'
  END                                                AS channel,
  country_re_lookup                                  AS country_re,
  wh_re_lookup                                       AS wh_re,
  CASE WHEN TRIM(pg) = 'XFP,XFP+' THEN 'XFP' ELSE TRIM(pg) END AS prod_series_re,
  CASE
    WHEN ic_tor_total_usd_unit IS NOT NULL THEN 'MATCHED_STG_ITEM_COST'
    WHEN tor_total_unit        IS NOT NULL THEN 'MATCHED_LEGACY_MAP_ITEM_COST'
    ELSE                                        'UNMAPPED_ITEM_COST'
  END                                                AS item_cost_match_status,
  CASE WHEN country_re_lookup IS NULL THEN 'UNMAPPED' ELSE 'MAPPED' END AS country_mapping_status,
  CASE WHEN oem_re_lookup IS NULL AND TRIM(end_cust) NOT IN ('Disti', '') THEN 'FALLBACK'
       ELSE 'MAPPED' END                             AS oem_mapping_status,
  ic_fx_rate                                         AS item_cost_fx_rate,
  ic_fx_rate_status                                  AS item_cost_fx_rate_status,
  ic_cost_total_usd_unit                             AS item_cost_total_usd_unit,
  CAST(NULL AS VARCHAR)                              AS load_run_id,
  CURRENT_TIMESTAMP                                  AS loaded_at
FROM final
