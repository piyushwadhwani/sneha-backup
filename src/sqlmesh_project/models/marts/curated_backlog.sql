-- config:
--   kind: table

SELECT
  '{{ var("report_month") }}' AS report_month,
  b.snapshot_date,
  b.customer_code,
  b.customer_name,
  b.customer_segment,
  b.customer_region,
  b.item_code,
  b.item_name,
  b.product_family,
  b.site_code,
  b.site_name,
  b.order_number,
  b.order_value,
  b.quantity,
  b.expected_ship_date,
  b.mapping_status,
  CURRENT_TIMESTAMP AS loaded_at
FROM {{ ref('backlog_enriched') }} b
