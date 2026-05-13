-- Staging model: map_cost_multiplier
-- Cost multiplier per EMT_SUPPLIER2 for Consol SM$ calculation.
-- Known values: ASCA/FOC=0.870098, VIE=0.92, IND/DEFAULT=0.900408.
-- Source: mappings/current/wh_cost_multiplier.xlsx prepared to parquet.
-- DEFAULT row provides the fallback for unmapped warehouse codes.

MODEL (
  name reporting_automation.map_cost_multiplier,
  kind FULL,
  dialect duckdb,
  description 'Cost multiplier per EMT_SUPPLIER2 warehouse for Consol SM$ formula'
);

SELECT
  emt_supplier2,
  multiplier
FROM (
  SELECT
    UPPER(TRIM(CAST(emt_supplier2 AS VARCHAR))) AS emt_supplier2,
    TRY_CAST(multiplier           AS DOUBLE)   AS multiplier,
    ROW_NUMBER() OVER (
      PARTITION BY UPPER(TRIM(CAST(emt_supplier2 AS VARCHAR)))
      ORDER BY (SELECT NULL)
    ) AS rn
  FROM read_parquet(@prepared_path('wh_cost_multiplier.parquet'))
  WHERE NULLIF(TRIM(CAST(emt_supplier2 AS VARCHAR)), '') IS NOT NULL
)
WHERE rn = 1
