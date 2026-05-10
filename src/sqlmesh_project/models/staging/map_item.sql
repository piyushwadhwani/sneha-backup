-- -- Staging model: map_item
-- -- Loads the item mapping from the month-snapshot parquet.
-- -- Keyed on item_code; exposes name, product_family, product_line.
-- --
-- -- Path resolved via @prepared_path macro from report_month or PREPARED_DATA_DIR

-- MODEL (
--   name reporting_automation.map_item,
--   kind FULL,
--   dialect duckdb,
--   description 'Item mapping: code -> name, product family, product line'
-- );

-- SELECT DISTINCT
--   NULLIF(TRIM(item_code),       '') AS item_code,
--   NULLIF(TRIM(item_name),       '') AS item_name,
--   NULLIF(TRIM(product_family),  '') AS product_family,
--   NULLIF(TRIM(product_line),    '') AS product_line
-- FROM read_parquet(@prepared_path('item_mapping.parquet'))
-- WHERE NULLIF(TRIM(item_code), '') IS NOT NULL
