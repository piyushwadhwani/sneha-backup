-- Staging model: map_cost_multiplier
-- Cost multiplier per EMT_SUPPLIER2 for Consol SM$ calculation.
-- Source: raw_wh_cost_mult table registered by src/run_sqlmesh.py from
-- mappings/current/wh_cost_multiplier.xlsx (non-SCD reference lookup).
-- DEFAULT row provides the fallback for unmapped warehouse codes.

MODEL (
  name main.map_cost_multiplier,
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
  FROM main.raw_wh_cost_mult
  WHERE NULLIF(TRIM(CAST(emt_supplier2 AS VARCHAR)), '') IS NOT NULL
)
WHERE rn = 1
