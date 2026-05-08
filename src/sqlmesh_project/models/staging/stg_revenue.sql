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
  TRY_CAST(inv_date AS DATE)                                    AS date,
  NULLIF(TRIM(CAST(bill_to AS VARCHAR)), '')                    AS customer_code,
  NULLIF(TRIM(CAST(item_number AS VARCHAR)), '')                AS item_code,
  NULLIF(TRIM(CAST(site AS VARCHAR)), '')                       AS site_code,
  NULLIF(TRIM(CAST(sales_order AS VARCHAR)), '')                AS order_number,
  COALESCE(
    TRY_CAST(ext_inv_val_originalcurrency AS DECIMAL(15,2)),
    TRY_CAST(ext_inv_val_usd AS DECIMAL(15,2))
  )                                                              AS revenue_amount,
  TRY_CAST(qty_invoiced AS DECIMAL(15,4))                        AS quantity,
  COALESCE(NULLIF(TRIM(CAST(currency_original AS VARCHAR)), ''), 'USD') AS currency
FROM read_parquet(@PREPARED_REVENUE_PATH)
WHERE COALESCE(
    TRY_CAST(ext_inv_val_originalcurrency AS DECIMAL(15,2)),
    TRY_CAST(ext_inv_val_usd AS DECIMAL(15,2))
  ) > 0
  AND TRY_CAST(inv_date AS DATE) IS NOT NULL
