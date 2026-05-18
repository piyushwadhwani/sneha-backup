-- Staging model: map_billto_customer
-- Bill-to code to billto customer name RE lookup.
-- Source: raw_billto_customer table registered by src/run_sqlmesh.py from
-- mappings/current/billto_customer_lookup.xlsx (non-SCD reference lookup).

MODEL (
  name main.map_billto_customer,
  kind FULL,
  dialect duckdb,
  description 'Bill-to code to billto customer name RE reporting label lookup'
);

SELECT
  bill_to_key,
  billto_cust_name_re
FROM (
  SELECT
    UPPER(TRIM(CAST(bill_to_key       AS VARCHAR))) AS bill_to_key,
    TRIM(CAST(billto_cust_name_re     AS VARCHAR))  AS billto_cust_name_re,
    ROW_NUMBER() OVER (
      PARTITION BY UPPER(TRIM(CAST(bill_to_key AS VARCHAR)))
      ORDER BY (SELECT NULL)
    ) AS rn
  FROM main.raw_billto_customer
  WHERE NULLIF(TRIM(CAST(bill_to_key AS VARCHAR)), '') IS NOT NULL
)
WHERE rn = 1
