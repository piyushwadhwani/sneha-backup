-- Staging model: stg_item_cost
-- Reads raw_item_cost (table registered by src/run_sqlmesh.py from
-- prepare_data.prepare()['item_cost']).  Joins per-domain FX rates and
-- computes USD unit costs.  Two rank columns drive the mart join strategy:
--   item_cost_rank        - best row per (domain, site, item_number) -> exact match
--   item_cost_domain_rank - best row per (domain, item_number)        -> fallback match

MODEL (
  name main.stg_item_cost,
  kind FULL,
  dialect duckdb,
  description 'Item-level cost data, FX-adjusted to USD unit costs'
);

WITH raw AS (
  SELECT
    UPPER(TRIM(COALESCE(
      NULLIF(TRIM(CAST(source_domain AS VARCHAR)), ''),
      CASE
        WHEN UPPER(CAST(source_file AS VARCHAR)) LIKE '%HSIOCHN%'  THEN 'HSIOCHN'
        WHEN UPPER(CAST(source_file AS VARCHAR)) LIKE '%HSIOCFC%'  THEN 'HSIOCFC'
        WHEN UPPER(CAST(source_file AS VARCHAR)) LIKE '%HSIOIN%'   THEN 'HSIOIN'
        WHEN UPPER(CAST(source_file AS VARCHAR)) LIKE '%HSIOVTNM%' THEN 'HSIOVTNM'
        ELSE ''
      END
    ))) AS domain,
    UPPER(TRIM(CAST(site            AS VARCHAR))) AS site,
    UPPER(TRIM(CAST(item            AS VARCHAR))) AS item_number,
    TRIM(CAST(COALESCE(cost_set,      '') AS VARCHAR)) AS cost_set,
    TRIM(CAST(COALESCE(cost_set_type, '') AS VARCHAR)) AS cost_set_type,
    TRY_CAST(cost_total    AS DOUBLE)  AS cost_total_local,
    CAST(cost_update       AS VARCHAR) AS cost_update,
    COALESCE(TRY_CAST(material_tl    AS DOUBLE), 0.0) AS material_tl_local,
    COALESCE(TRY_CAST(labor_tl       AS DOUBLE), 0.0) AS labor_tl_local,
    COALESCE(TRY_CAST(burden_tl      AS DOUBLE), 0.0) AS burden_tl_local,
    COALESCE(TRY_CAST(overhead_tl    AS DOUBLE), 0.0) AS overhead_tl_local,
    COALESCE(TRY_CAST(subcontract_tl AS DOUBLE), 0.0) AS subcontract_tl_local,
    COALESCE(TRY_CAST(material_ll    AS DOUBLE), 0.0) AS material_ll_local,
    COALESCE(TRY_CAST(labor_ll       AS DOUBLE), 0.0) AS labor_ll_local,
    COALESCE(TRY_CAST(burden_ll      AS DOUBLE), 0.0) AS burden_ll_local,
    COALESCE(TRY_CAST(overhead_ll    AS DOUBLE), 0.0) AS overhead_ll_local,
    COALESCE(TRY_CAST(subcontract_ll AS DOUBLE), 0.0) AS subcontract_ll_local,
    CAST(source_key        AS VARCHAR) AS source_key
  FROM main.raw_item_cost
  WHERE NULLIF(TRIM(CAST(item AS VARCHAR)), '') IS NOT NULL
),

fx AS (
  SELECT domain, item_cost_fx_rate
  FROM main.map_item_cost_fx_rates
  WHERE domain <> 'DEFAULT'
),

default_fx AS (
  SELECT item_cost_fx_rate
  FROM main.map_item_cost_fx_rates
  WHERE domain = 'DEFAULT'
  LIMIT 1
),

joined AS (
  SELECT
    r.*,
    COALESCE(fx.item_cost_fx_rate, (SELECT item_cost_fx_rate FROM default_fx), 1.0) AS item_cost_fx_rate,
    CASE
      WHEN fx.item_cost_fx_rate IS NOT NULL THEN 'KNOWN_DOMAIN_FX'
      ELSE                                       'DEFAULT_FX_RATE'
    END AS item_cost_fx_rate_status
  FROM raw r
  LEFT JOIN fx ON r.domain = fx.domain
),

ranked AS (
  SELECT
    j.*,
    COALESCE(j.cost_total_local, 0.0) * j.item_cost_fx_rate                                                    AS cost_total_usd_unit,
    (j.material_tl_local    + j.material_ll_local)                               * j.item_cost_fx_rate          AS dm_usd_unit,
    (j.labor_tl_local       + j.labor_ll_local)                                  * j.item_cost_fx_rate          AS dl_usd_unit,
    (j.burden_tl_local + j.burden_ll_local + j.overhead_tl_local + j.overhead_ll_local) * j.item_cost_fx_rate  AS burden_usd_unit,
    (j.subcontract_tl_local + j.subcontract_ll_local)                            * j.item_cost_fx_rate          AS landing_usd_unit,

    ROW_NUMBER() OVER (
      PARTITION BY j.domain, j.site, j.item_number
      ORDER BY
        CASE WHEN LOWER(j.cost_set)      = 'standard' THEN 0 ELSE 1 END,
        CASE WHEN LOWER(j.cost_set_type) = 'gl'       THEN 0 ELSE 1 END,
        TRY_CAST(j.cost_update AS DATE) DESC NULLS LAST,
        j.source_key
    ) AS item_cost_rank,

    ROW_NUMBER() OVER (
      PARTITION BY j.domain, j.item_number
      ORDER BY
        CASE WHEN LOWER(j.cost_set)      = 'standard' THEN 0 ELSE 1 END,
        CASE WHEN LOWER(j.cost_set_type) = 'gl'       THEN 0 ELSE 1 END,
        TRY_CAST(j.cost_update AS DATE) DESC NULLS LAST,
        j.source_key
    ) AS item_cost_domain_rank
  FROM joined j
)

SELECT
  domain,
  site,
  item_number,
  cost_set,
  cost_set_type,
  cost_total_local,
  material_tl_local,
  labor_tl_local,
  burden_tl_local,
  overhead_tl_local,
  subcontract_tl_local,
  material_ll_local,
  labor_ll_local,
  burden_ll_local,
  overhead_ll_local,
  subcontract_ll_local,
  item_cost_fx_rate,
  item_cost_fx_rate_status,
  cost_total_usd_unit,
  dm_usd_unit,
  dl_usd_unit,
  burden_usd_unit,
  landing_usd_unit,
  item_cost_rank,
  item_cost_domain_rank,
  source_key
FROM ranked
