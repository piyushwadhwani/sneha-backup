-- Mart model: mart_customer_con_wide
--
-- Purpose: report-ready table for the Customer CON sheet.
-- One row per end_cust. Columns match the Excel layout:
--   current month: SP Ext US$, Consol SM$, DM$, SM%, DM%, Mix, Vol, Total
--   historical months M1–M4: SP Ext US$, SM%, DM% (labelled with their YYYYMM)
--
-- Column naming convention:
--   current_*   = current report month (= @report_yyyymm())
--   m1_*        = 1 month prior
--   m2_*        = 2 months prior
--   m3_*        = 3 months prior
--   m4_*        = 4 months prior
--
-- Historical months use conditional aggregation (not DuckDB PIVOT) so that the
-- query is portable and the month labels are visible in column names.
-- The *_yyyymm metadata columns tell the Excel writer which date to display in
-- the header row.
--
-- Parameters (SQLMesh variables):
--   report_month  — YYYY-MM string, e.g. "2026-04" (default)
--
-- Customer universe: the UNION of all end_cust values present across the current
-- and all four historical months. Customers that appear in only one period will
-- have NULLs for months where they have no data.

MODEL (
  name    main.mart_customer_con_wide,
  kind    VIEW,
  dialect duckdb,
  description 'Report-ready wide table for Customer CON sheet, current + 4 historical months'
);

-- Phase 9 adaptation: sources rewired to the main.* models that read from
-- main.fact_revenue_adjusted; kind FULL -> VIEW (cheap pivot, re-evaluated
-- per @period).

WITH monthly AS (
  SELECT * FROM main.mart_customer_con_monthly
),

bridge AS (
  SELECT * FROM main.mart_customer_con_bridge
),

-- Customer universe: every customer that appears in any of the 5 displayed months.
customer_universe AS (
  SELECT DISTINCT end_cust
  FROM monthly
  WHERE inv_yyyymm IN (
    @report_yyyymm(),
    @prior_yyyymm(1),
    @prior_yyyymm(2),
    @prior_yyyymm(3),
    @prior_yyyymm(4)
  )
),

-- Pivot: one row per customer with current + 4 historical months as columns.
-- NULL = customer had no invoiced CON revenue in that month.
pivoted AS (
  SELECT
    u.end_cust,
    'CON'                AS item_group,

    -- ── Current month (M0) ────────────────────────────────────────────────────
    @report_yyyymm()     AS current_yyyymm,

    MAX(CASE WHEN m.inv_yyyymm = @report_yyyymm() THEN m.sp_ext_usd      END) AS current_sp_ext_usd,
    MAX(CASE WHEN m.inv_yyyymm = @report_yyyymm() THEN m.consol_sm_dollar END) AS current_consol_sm_dollar,
    MAX(CASE WHEN m.inv_yyyymm = @report_yyyymm() THEN m.dm_dollar        END) AS current_dm_dollar,
    MAX(CASE WHEN m.inv_yyyymm = @report_yyyymm() THEN m.consol_sm_pct    END) AS current_consol_sm_pct,
    MAX(CASE WHEN m.inv_yyyymm = @report_yyyymm() THEN m.dm_pct           END) AS current_dm_pct,

    -- Mix / Vol / Total from the bridge model
    MAX(b.mix)   AS mix,
    MAX(b.vol)   AS vol,
    MAX(b.total) AS total,

    -- ── M1: prior month ───────────────────────────────────────────────────────
    @prior_yyyymm(1)     AS m1_yyyymm,
    MAX(CASE WHEN m.inv_yyyymm = @prior_yyyymm(1) THEN m.sp_ext_usd   END) AS m1_sp_ext_usd,
    MAX(CASE WHEN m.inv_yyyymm = @prior_yyyymm(1) THEN m.consol_sm_pct END) AS m1_consol_sm_pct,
    MAX(CASE WHEN m.inv_yyyymm = @prior_yyyymm(1) THEN m.dm_pct        END) AS m1_dm_pct,

    -- ── M2: 2 months prior ────────────────────────────────────────────────────
    @prior_yyyymm(2)     AS m2_yyyymm,
    MAX(CASE WHEN m.inv_yyyymm = @prior_yyyymm(2) THEN m.sp_ext_usd   END) AS m2_sp_ext_usd,
    MAX(CASE WHEN m.inv_yyyymm = @prior_yyyymm(2) THEN m.consol_sm_pct END) AS m2_consol_sm_pct,
    MAX(CASE WHEN m.inv_yyyymm = @prior_yyyymm(2) THEN m.dm_pct        END) AS m2_dm_pct,

    -- ── M3: 3 months prior ────────────────────────────────────────────────────
    @prior_yyyymm(3)     AS m3_yyyymm,
    MAX(CASE WHEN m.inv_yyyymm = @prior_yyyymm(3) THEN m.sp_ext_usd   END) AS m3_sp_ext_usd,
    MAX(CASE WHEN m.inv_yyyymm = @prior_yyyymm(3) THEN m.consol_sm_pct END) AS m3_consol_sm_pct,
    MAX(CASE WHEN m.inv_yyyymm = @prior_yyyymm(3) THEN m.dm_pct        END) AS m3_dm_pct,

    -- ── M4: 4 months prior ────────────────────────────────────────────────────
    @prior_yyyymm(4)     AS m4_yyyymm,
    MAX(CASE WHEN m.inv_yyyymm = @prior_yyyymm(4) THEN m.sp_ext_usd   END) AS m4_sp_ext_usd,
    MAX(CASE WHEN m.inv_yyyymm = @prior_yyyymm(4) THEN m.consol_sm_pct END) AS m4_consol_sm_pct,
    MAX(CASE WHEN m.inv_yyyymm = @prior_yyyymm(4) THEN m.dm_pct        END) AS m4_dm_pct

  FROM customer_universe u
  LEFT JOIN monthly m ON u.end_cust = m.end_cust
  LEFT JOIN bridge  b ON u.end_cust = b.end_cust

  GROUP BY u.end_cust
)

SELECT *
FROM pivoted
ORDER BY COALESCE(current_sp_ext_usd, 0) DESC
