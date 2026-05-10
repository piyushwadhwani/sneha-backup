-- -- Staging model: map_customer
-- -- Loads the customer mapping from the month-snapshot parquet.
-- -- Keyed on customer_code; exposes name, region, segment.
-- --
-- -- Required variable: PREPARED_CUSTOMER_MAPPING_PATH

-- MODEL (
--   name reporting_automation.map_customer,
--   kind FULL,
--   dialect duckdb,
--   description 'Customer mapping: code -> name, region, segment'
-- );

-- SELECT DISTINCT
--   NULLIF(TRIM(customer_code),    '') AS customer_code,
--   NULLIF(TRIM(customer_name),    '') AS customer_name,
--   NULLIF(TRIM(region),           '') AS customer_region,
--   NULLIF(TRIM(segment),          '') AS customer_segment
-- FROM read_parquet(@prepared_path('customer_mapping.parquet'))
-- WHERE NULLIF(TRIM(customer_code), '') IS NOT NULL
