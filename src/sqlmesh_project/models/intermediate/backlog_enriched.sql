-- config:
--   kind: table
--   grain:
--     - order_number
--     - snapshot_date

SELECT
  b.snapshot_date,
  b.customer_code,
  b.item_code,
  b.site_code,
  b.order_number,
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
  b.order_value,
  b.order_value * COALESCE(c.mapping_fx_rate, {{ var("fx_rate") }}) AS order_value_reporting_currency,
  b.quantity,
  b.expected_ship_date,
  CASE WHEN c.customer_code IS NULL THEN 'UNMAPPED' ELSE 'MAPPED' END AS mapping_status
FROM {{ ref('stg_backlog') }} b
LEFT JOIN {{ ref('map_customer') }} c ON b.customer_code = c.customer_code
LEFT JOIN {{ ref('map_item') }} i ON b.item_code = i.item_code
LEFT JOIN {{ ref('map_site') }} s ON b.site_code = s.site_code
WHERE b.snapshot_date IS NOT NULL
  AND b.customer_code IS NOT NULL
  AND b.order_value IS NOT NULL
