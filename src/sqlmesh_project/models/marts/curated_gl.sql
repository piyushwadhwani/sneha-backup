-- config:
--   kind: table

SELECT
  '{{ var("report_month") }}' AS report_month,
  g.date,
  g.account_code,
  g.account_name,
  g.category,
  g.description,
  g.debit,
  g.credit,
  g.net_amount,
  g.reference,
  g.period,
  g.journal_type,
  g.mapping_status,
  CURRENT_TIMESTAMP AS loaded_at
FROM {{ ref('gl_enriched') }} g
WHERE DATE_TRUNC('month', g.date) = DATE_TRUNC('month', CAST('{{ var("report_month") }}-01' AS DATE))
