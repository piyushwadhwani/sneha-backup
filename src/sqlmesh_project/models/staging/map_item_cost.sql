-- Staging model: map_item_cost
-- Per-item cost lookup by warehouse code (ASCA, FOC, IND, VIE).
-- Source: mappings/current/item_cost_lookup.xlsx prepared to parquet.
-- Deduplicates by (warehouse_code, item_number), keeping first row.

MODEL (
  name reporting_automation.map_item_cost,
  kind FULL,
  dialect duckdb,
  description 'Per-item cost lookup: DM, DL, Burden, TOR Landing, TOR Total (per unit) by warehouse'
);

SELECT
  warehouse_code,
  item_number,
  consol_usd_dm_unit,
  consol_usd_dl_unit,
  consol_usd_burden_unit,
  tor_landing_unit,
  tor_total_unit
FROM (
  SELECT
    UPPER(TRIM(CAST(warehouse_code      AS VARCHAR))) AS warehouse_code,
    UPPER(TRIM(CAST(item_number         AS VARCHAR))) AS item_number,
    TRY_CAST(consol_usd_dm_unit         AS DOUBLE)   AS consol_usd_dm_unit,
    TRY_CAST(consol_usd_dl_unit         AS DOUBLE)   AS consol_usd_dl_unit,
    TRY_CAST(consol_usd_burden_unit     AS DOUBLE)   AS consol_usd_burden_unit,
    TRY_CAST(tor_landing_unit           AS DOUBLE)   AS tor_landing_unit,
    TRY_CAST(tor_total_unit             AS DOUBLE)   AS tor_total_unit,
    ROW_NUMBER() OVER (
      PARTITION BY
        UPPER(TRIM(CAST(warehouse_code AS VARCHAR))),
        UPPER(TRIM(CAST(item_number    AS VARCHAR)))
      ORDER BY (SELECT NULL)
    ) AS rn
  FROM read_parquet(@prepared_path('item_cost_lookup.parquet'))
  WHERE NULLIF(TRIM(CAST(warehouse_code AS VARCHAR)), '') IS NOT NULL
    AND NULLIF(TRIM(CAST(item_number    AS VARCHAR)), '') IS NOT NULL
)
WHERE rn = 1
