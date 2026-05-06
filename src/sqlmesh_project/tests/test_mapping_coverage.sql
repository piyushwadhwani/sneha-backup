-- Test: Alert if > 5% of revenue is UNMAPPED
SELECT COUNT(*) as unmapped_rows, COUNT(*) * 100.0 / (SELECT COUNT(*) FROM {{ ref('curated_revenue') }}) as pct_unmapped
FROM {{ ref('curated_revenue') }}
WHERE mapping_status = 'UNMAPPED'
HAVING pct_unmapped > 5
