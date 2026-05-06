-- config:
--   kind: table
--   materialization: table
--   audits:
--     - assert_not_null:
--         columns: [order_number, date, customer_code, revenue_amount]

SELECT
  '{{ var("report_month") }}' AS report_month,
  r.date,
  r.customer_code,
  r.customer_name,
  r.customer_segment,
  r.customer_region,
  r.item_code,
  r.item_name,
  r.product_family,
  r.product_line,
  r.site_code,
  r.site_name,
  r.site_region,
  r.site_country,
  r.order_number,
  r.revenue_amount,
  r.revenue_reporting_currency,
  r.quantity,
  r.currency,
  r.reporting_currency,
  r.mapping_status,
  CURRENT_TIMESTAMP AS loaded_at
FROM {{ ref('revenue_enriched') }} r
WHERE DATE_TRUNC('month', r.date) = DATE_TRUNC('month', CAST('{{ var("report_month") }}-01' AS DATE))
