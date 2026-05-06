-- Test: No duplicate order_number within same date + customer
SELECT order_number, date, customer_code, COUNT(*) as cnt
FROM {{ ref('curated_revenue') }}
GROUP BY order_number, date, customer_code
HAVING COUNT(*) > 1
