-- Staging model: map_customer_oem
-- End-customer to OEM_RE classification lookup.
-- Mirrors Ledger!D:E: end_cust_key -> oem_re.
-- Source: mappings/current/customer_oem_lookup.xlsx prepared to parquet.

MODEL (
  name reporting_automation.map_customer_oem,
  kind FULL,
  dialect duckdb,
  description 'End customer key to OEM_RE reporting label lookup'
);

SELECT
  end_cust_key,
  oem_re
FROM (
  SELECT
    UPPER(TRIM(CAST(end_cust_key AS VARCHAR))) AS end_cust_key,
    TRIM(CAST(oem_re             AS VARCHAR))  AS oem_re,
    ROW_NUMBER() OVER (
      PARTITION BY UPPER(TRIM(CAST(end_cust_key AS VARCHAR)))
      ORDER BY (SELECT NULL)
    ) AS rn
  FROM read_parquet(@prepared_path('customer_oem_lookup.parquet'))
  WHERE NULLIF(TRIM(CAST(end_cust_key AS VARCHAR)), '') IS NOT NULL
)
WHERE rn = 1
