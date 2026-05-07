-- Intermediate model: revenue_item_group_enriched
-- Unions HSIOCFC and HSIOCHN revenue, then LEFT JOINs ItemGroupMapping on PC.
-- The original PG and Item Group columns from the source files are preserved
-- as pg_original / item_group_original.
-- The mapping-resolved values are pg_new / item_group_new.
-- A NULL item_group_new means the PC was not found in ItemGroupMapping.

MODEL (
  name reporting_automation.revenue_item_group_enriched,
  kind FULL,
  dialect duckdb,
  description 'HSIOCFC + HSIOCHN revenue enriched with ItemGroupMapping (PG and Item Group replaced)'
);

WITH combined AS (
  SELECT * FROM reporting_automation.stg_hsiocfc_revenue
  UNION ALL
  SELECT * FROM reporting_automation.stg_hsiochn_revenue
)
SELECT
  c.source_file,
  c.inv_yyyymm,
  c.inv_date,
  c.ord_yyyymm,
  c.ord_date,
  c.end_cust,
  c.bill_to,
  c.customer_name,
  c.cust_type,
  c.order_line,
  c.sales_order,
  c.line,
  c.customer_po,
  c.ord_type,
  c.invoice_number,
  -- Original values preserved for audit
  c.pc                       AS pc,
  c.pg                       AS pg_original,
  c.item_group               AS item_group_original,
  -- Mapped values (NULL when PC not in ItemGroupMapping)
  m.pg_mapped                AS pg_new,
  m.item_group_mapped        AS item_group_new,
  -- Match flag for QC
  CASE
    WHEN m.pc IS NOT NULL THEN 'MAPPED'
    WHEN c.pc IS NULL     THEN 'NO_PC'
    ELSE                       'UNMAPPED'
  END                        AS item_group_mapping_status,
  -- Remaining columns
  c.item_number,
  c.pn_no_hyphen,
  c.customer_item,
  c.qty_invoiced,
  c.ext_inv_val_usd,
  c.ship_to,
  c.ship_to_cust,
  c.ship_to_country,
  c.ship_to_city,
  c.price_usd,
  c.std_cost_usd,
  c.ext_gm_usd,
  c.ext_inv_val_orig,
  c.price_orig,
  c.std_cost_orig,
  c.ext_gm_orig,
  c.description,
  c.site,
  c.emt_supplier,
  c.emt_supplier2,
  c.emt_type,
  c.user_id,
  c.item_added,
  c.design_group,
  c.remarks,
  c.exch_rates,
  c.domain,
  c.currency_original,
  CURRENT_TIMESTAMP          AS loaded_at
FROM combined c
LEFT JOIN reporting_automation.map_item_group m
  ON c.pc = m.pc
