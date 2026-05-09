-- Staging model: stg_backlog
-- Reads prepared order-backlog parquet (produced by prepare_data.py).
-- Casts types; removes blank/null rows that lack key fields.
--
-- Path resolved via @prepared_path macro from report_month or PREPARED_DATA_DIR

MODEL (
  name reporting_automation.stg_backlog,
  kind FULL,
  dialect duckdb,
  description 'Staged backlog: typed and cleaned from prepared parquet'
);

SELECT
  TRY_CAST(snapshot_date     AS DATE)           AS snapshot_date,
  NULLIF(TRIM(customer_code), '')                AS customer_code,
  NULLIF(TRIM(item_code),     '')                AS item_code,
  NULLIF(TRIM(site_code),     '')                AS site_code,
  NULLIF(TRIM(order_number),  '')                AS order_number,
  TRY_CAST(order_value        AS DECIMAL(15,2))  AS order_value,
  TRY_CAST(quantity           AS DECIMAL(15,4))  AS quantity,
  TRY_CAST(expected_ship_date AS DATE)           AS expected_ship_date
FROM read_parquet(@prepared_path('backlog.parquet'))
WHERE TRY_CAST(order_value AS DECIMAL(15,2)) > 0
  AND TRY_CAST(snapshot_date AS DATE) IS NOT NULL
