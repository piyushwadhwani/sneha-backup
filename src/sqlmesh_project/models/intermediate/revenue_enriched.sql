-- Intermediate model: revenue_enriched
-- Joins staged revenue to customer, item, and site mappings.
-- Adds mapping_status (MAPPED / UNMAPPED) for every row.
-- FX conversion applied using the site's reporting_currency or the global fx_rate.
-- No business formatting here — that belongs in the mart layer.

MODEL (
  name reporting_automation.revenue_enriched,
  kind FULL,
  dialect duckdb,
  description 'Revenue enriched with customer, item, site mappings and FX conversion'
);

SELECT
  r.date,
  r.customer_code,
  r.item_code,
  r.site_code,
  r.order_number,
  r.source_key,
  r.source_file,
  r.source_domain,
  r.domain,
  c.customer_name,
  c.customer_region,
  c.customer_segment,
  i.item_name,
  i.product_family,
  i.product_line,
  s.site_name,
  s.site_region,
  s.site_country,
  s.reporting_currency,
  r.revenue_amount,
  CASE
    WHEN r.currency != s.reporting_currency
      THEN r.revenue_amount * CAST(@fx_rate AS DOUBLE)
    ELSE r.revenue_amount
  END                                           AS revenue_reporting_currency,
  r.quantity,
  r.currency                                    AS transaction_currency,
  CASE
    WHEN c.customer_code IS NULL THEN 'UNMAPPED'
    ELSE 'MAPPED'
  END                                           AS mapping_status
FROM reporting_automation.stg_revenue r
LEFT JOIN reporting_automation.map_customer c ON r.customer_code = c.customer_code
LEFT JOIN reporting_automation.map_item     i ON r.item_code     = i.item_code
LEFT JOIN reporting_automation.map_site     s ON r.site_code     = s.site_code
WHERE r.date            IS NOT NULL
  AND r.customer_code   IS NOT NULL
  AND r.revenue_amount  IS NOT NULL
