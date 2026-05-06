-- config:
--   kind: table

SELECT
  g.date,
  g.account_code,
  g.description,
  g.debit,
  g.credit,
  g.debit - g.credit AS net_amount,
  g.reference,
  g.period,
  g.journal_type,
  a.account_name,
  a.category,
  CASE WHEN a.account_code IS NULL THEN 'UNMAPPED' ELSE 'MAPPED' END AS mapping_status
FROM {{ ref('stg_gl') }} g
LEFT JOIN {{ ref('map_account') }} a ON g.account_code = a.account_code
WHERE g.date IS NOT NULL
  AND g.account_code IS NOT NULL
