-- Staging model: stg_item_cost
-- Reads raw_item_cost (table registered by src/run_sqlmesh.py from
-- prepare_data.prepare()['item_cost']).  Joins per-domain FX rates and
-- computes USD unit costs using the SQL DB 2026 workbook formulas:
--
--   Local DM     = Material TL + Material LL + Subcontract TL + Subcontract LL
--   Local DL     = Labor TL + Labor LL
--   Local Burden = Burden TL + Overhead TL + Burden LL + Overhead LL
--
--   Consol USD DM     = Local DM     * item_cost_fx_rate
--   Consol USD DL     = Local DL     * item_cost_fx_rate
--   Consol USD Burden = Local Burden * item_cost_fx_rate
--
--   Per-domain TOR factor:
--     HSIOCHN / HSIOCFC : * 1.15
--     HSIOIN            : / 0.90   (= * 1.111111...)
--     HSIOVTNM          : * 1.08
--
--   Tor DM USD     = Consol USD DM     * tor_factor
--   Tor DL USD     = Consol USD DL     * tor_factor
--   Tor USD Burden = Consol USD Burden * tor_factor
--   Tor Material   = ROUND(Tor DM USD + Tor DL USD + Tor USD Burden, 5)
--
--   Per-domain Landing %:
--     HSIOCHN / HSIOCFC / HSIOIN : 0.0041
--     HSIOVTNM                   : 0.008
--   Tor Landing = ROUND(Tor Material * landing_pct, 5)
--   TOR Total   = Tor Material + Tor Landing
--
-- Subcontract is part of DM.  Landing is derived from TOR Material, NOT from
-- subcontract.  cost_total_usd_unit is the Consol USD Total = DM + DL + Burden.
--
-- Two rank columns drive the mart join strategy:
--   item_cost_rank        - best row per (domain, site, item_number) -> exact match
--   item_cost_domain_rank - best row per (domain, item_number)        -> fallback match

MODEL (
  name main.stg_item_cost,
  kind FULL,
  dialect duckdb,
  description 'Item-level cost data, FX-adjusted to USD unit costs (workbook 2026 formulas).'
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
    END AS item_cost_fx_rate_status,
    -- TOR factor: workbook 2026 per-domain markup
    CASE r.domain
      WHEN 'HSIOCHN'  THEN 1.15
      WHEN 'HSIOCFC'  THEN 1.15
      WHEN 'HSIOIN'   THEN 1.0 / 0.90
      WHEN 'HSIOVTNM' THEN 1.08
      ELSE 1.0
    END AS tor_factor,
    -- Landing rate: 0.41% for CHN/CFC/IN, 0.8% for VTNM
    CASE r.domain
      WHEN 'HSIOCHN'  THEN 0.0041
      WHEN 'HSIOCFC'  THEN 0.0041
      WHEN 'HSIOIN'   THEN 0.0041
      WHEN 'HSIOVTNM' THEN 0.008
      ELSE 0.0
    END AS landing_pct
  FROM raw r
  LEFT JOIN fx ON r.domain = fx.domain
),

components AS (
  SELECT
    j.*,
    -- Local-currency component sums (workbook: subcontract is part of DM).
    (j.material_tl_local + j.material_ll_local
       + j.subcontract_tl_local + j.subcontract_ll_local)                AS dm_local,
    (j.labor_tl_local    + j.labor_ll_local)                             AS dl_local,
    (j.burden_tl_local   + j.overhead_tl_local
       + j.burden_ll_local + j.overhead_ll_local)                        AS burden_local
  FROM joined j
),

usd_components AS (
  SELECT
    c.*,
    c.dm_local     * c.item_cost_fx_rate AS dm_usd_unit,
    c.dl_local     * c.item_cost_fx_rate AS dl_usd_unit,
    c.burden_local * c.item_cost_fx_rate AS burden_usd_unit
  FROM components c
),

tor AS (
  SELECT
    u.*,
    -- Consol USD Total = DM + DL + Burden (workbook column "Consol USD Total")
    (u.dm_usd_unit + u.dl_usd_unit + u.burden_usd_unit) AS cost_total_usd_unit,
    -- Tor DM/DL/Burden = Consol USD * tor_factor
    u.dm_usd_unit     * u.tor_factor AS tor_dm_usd_unit,
    u.dl_usd_unit     * u.tor_factor AS tor_dl_usd_unit,
    u.burden_usd_unit * u.tor_factor AS tor_burden_usd_unit
  FROM usd_components u
),

tor_rounded AS (
  SELECT
    t.*,
    -- Tor Material = ROUND(Tor DM + Tor DL + Tor Burden, 5)
    ROUND(t.tor_dm_usd_unit + t.tor_dl_usd_unit + t.tor_burden_usd_unit, 5) AS tor_material_usd_unit
  FROM tor t
),

ranked AS (
  SELECT
    tr.*,
    -- Tor Landing = ROUND(Tor Material * landing_pct, 5)
    ROUND(tr.tor_material_usd_unit * tr.landing_pct, 5)                        AS landing_usd_unit,
    -- TOR Total = Tor Material + Tor Landing
    tr.tor_material_usd_unit + ROUND(tr.tor_material_usd_unit * tr.landing_pct, 5) AS tor_total_usd_unit,

    ROW_NUMBER() OVER (
      PARTITION BY tr.domain, tr.site, tr.item_number
      ORDER BY
        CASE WHEN LOWER(tr.cost_set)      = 'standard' THEN 0 ELSE 1 END,
        CASE WHEN LOWER(tr.cost_set_type) = 'gl'       THEN 0 ELSE 1 END,
        TRY_CAST(tr.cost_update AS DATE) DESC NULLS LAST,
        tr.source_key
    ) AS item_cost_rank,

    ROW_NUMBER() OVER (
      PARTITION BY tr.domain, tr.item_number
      ORDER BY
        CASE WHEN LOWER(tr.cost_set)      = 'standard' THEN 0 ELSE 1 END,
        CASE WHEN LOWER(tr.cost_set_type) = 'gl'       THEN 0 ELSE 1 END,
        TRY_CAST(tr.cost_update AS DATE) DESC NULLS LAST,
        tr.source_key
    ) AS item_cost_domain_rank
  FROM tor_rounded tr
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
  tor_factor,
  landing_pct,
  dm_usd_unit,
  dl_usd_unit,
  burden_usd_unit,
  cost_total_usd_unit,
  tor_dm_usd_unit,
  tor_dl_usd_unit,
  tor_burden_usd_unit,
  tor_material_usd_unit,
  landing_usd_unit,
  tor_total_usd_unit,
  item_cost_rank,
  item_cost_domain_rank,
  source_key
FROM ranked
