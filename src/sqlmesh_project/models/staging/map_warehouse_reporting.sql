-- Staging model: map_warehouse_reporting
-- EMT_SUPPLIER2 to WH_RE reporting label.
-- Known mapping: ASCA->CHI, FOC->CHI, IND->IND, VIE->VIE.
-- Source: mappings/current/wh_reporting_lookup.xlsx prepared to parquet.

MODEL (
  name reporting_automation.map_warehouse_reporting,
  kind FULL,
  dialect duckdb,
  description 'EMT_SUPPLIER2 to WH_RE warehouse reporting label lookup'
);

SELECT
  emt_supplier2,
  wh_re
FROM (
  SELECT
    UPPER(TRIM(CAST(emt_supplier2 AS VARCHAR))) AS emt_supplier2,
    TRIM(CAST(wh_re               AS VARCHAR))  AS wh_re,
    ROW_NUMBER() OVER (
      PARTITION BY UPPER(TRIM(CAST(emt_supplier2 AS VARCHAR)))
      ORDER BY (SELECT NULL)
    ) AS rn
  FROM read_parquet(@prepared_path('wh_reporting_lookup.parquet'))
  WHERE NULLIF(TRIM(CAST(emt_supplier2 AS VARCHAR)), '') IS NOT NULL
)
WHERE rn = 1
