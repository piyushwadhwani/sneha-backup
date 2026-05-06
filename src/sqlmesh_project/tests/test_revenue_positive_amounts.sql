-- Test: All revenue amounts >= 0
SELECT COUNT(*) as failures
FROM {{ ref('curated_revenue') }}
WHERE revenue_amount < 0
HAVING COUNT(*) > 0
