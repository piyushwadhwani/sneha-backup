-- Test: No NULL values in critical revenue columns
SELECT COUNT(*) as failures
FROM {{ ref('curated_revenue') }}
WHERE order_number IS NULL
  OR date IS NULL
  OR customer_code IS NULL
  OR revenue_amount IS NULL
HAVING COUNT(*) > 0
