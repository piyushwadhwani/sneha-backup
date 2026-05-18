-- Staging model: map_item_cost_fx_rates
-- Maps item-cost source domain to its local-currency-to-USD conversion rate.
-- Source: raw_item_cost_fx_rates table registered by src/run_sqlmesh.py from
-- mappings/current/map_item_cost_fx_rates.csv (non-SCD reference lookup).
-- Includes a DEFAULT row as fallback for domains not explicitly listed.

MODEL (
  name main.map_item_cost_fx_rates,
  kind FULL,
  dialect duckdb,
  description 'Item-cost FX rates by source domain (local currency to USD). DEFAULT row provides fallback.'
);

SELECT
  domain,
  item_cost_fx_rate,
  currency_note
FROM (
  SELECT
    UPPER(TRIM(CAST(domain             AS VARCHAR))) AS domain,
    TRY_CAST(item_cost_fx_rate          AS DOUBLE)   AS item_cost_fx_rate,
    TRIM(CAST(currency_note             AS VARCHAR))  AS currency_note,
    ROW_NUMBER() OVER (
      PARTITION BY UPPER(TRIM(CAST(domain AS VARCHAR)))
      ORDER BY (SELECT NULL)
    ) AS rn
  FROM main.raw_item_cost_fx_rates
  WHERE NULLIF(TRIM(CAST(domain AS VARCHAR)), '') IS NOT NULL
)
WHERE rn = 1
