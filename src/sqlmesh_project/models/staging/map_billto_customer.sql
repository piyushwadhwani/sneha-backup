-- Staging model: map_billto_customer
-- Bill-to code to billto customer name RE lookup.
-- Mirrors Ledger!V:X, return col 3: bill_to_key -> billto_cust_name_re.
-- Source: mappings/current/billto_customer_lookup.xlsx prepared to parquet.

MODEL (
  name reporting_automation.map_billto_customer,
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
  FROM read_parquet(@prepared_path('billto_customer_lookup.parquet'))
  WHERE NULLIF(TRIM(CAST(bill_to_key AS VARCHAR)), '') IS NOT NULL
)
WHERE rn = 1
