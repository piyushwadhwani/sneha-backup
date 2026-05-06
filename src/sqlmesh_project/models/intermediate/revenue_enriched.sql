-- config:
--   kind: table
--   grain:
--     - order_number
--     - date

SELECT
  r.date,
  r.customer_code,
  r.item_code,
  r.site_code,
  r.order_number,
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
  r.revenue_amount * COALESCE(c.mapping_fx_rate, {{ var("fx_rate") }}) AS revenue_reporting_currency,
  r.quantity,
  r.currency,
  CASE WHEN c.customer_code IS NULL THEN 'UNMAPPED' ELSE 'MAPPED' END AS mapping_status
FROM {{ ref('stg_revenue') }} r
LEFT JOIN {{ ref('map_customer') }} c ON r.customer_code = c.customer_code
LEFT JOIN {{ ref('map_item') }} i ON r.item_code = i.item_code
LEFT JOIN {{ ref('map_site') }} s ON r.site_code = s.site_code
WHERE r.date IS NOT NULL
  AND r.customer_code IS NOT NULL
  AND r.revenue_amount IS NOT NULL
