-- Staging model: stg_revenue
-- Reads prepared revenue parquet (produced by prepare_data.py from raw Excel).
-- Column names are already normalised by Polars; this model only casts types
-- and removes blanks. No business joins here.
--
-- Required variable: PREPARED_REVENUE_PATH

MODEL (
  name reporting_automation.stg_revenue,
  kind FULL,
  dialect duckdb,
  description 'Staged revenue: typed and cleaned from prepared parquet'
);

SELECT
  TRY_CAST(date         AS DATE)           AS date,
  NULLIF(TRIM(customer_code), '')          AS customer_code,
  NULLIF(TRIM(item_code),     '')          AS item_code,
  NULLIF(TRIM(site_code),     '')          AS site_code,
  NULLIF(TRIM(order_number),  '')          AS order_number,
  TRY_CAST(revenue_amount AS DECIMAL(15,2)) AS revenue_amount,
  TRY_CAST(quantity       AS DECIMAL(15,4)) AS quantity,
  NULLIF(TRIM(currency),      '')          AS currency
FROM read_parquet(@PREPARED_REVENUE_PATH)
WHERE TRY_CAST(revenue_amount AS DECIMAL(15,2)) > 0
  AND TRY_CAST(date AS DATE) IS NOT NULL
