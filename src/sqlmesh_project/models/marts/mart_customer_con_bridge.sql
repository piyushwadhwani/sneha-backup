-- Mart model: mart_customer_con_bridge
--
-- Purpose: computes the Mix / Vol / Total margin bridge for the Customer CON
-- report, comparing the current report month against the immediately preceding
-- calendar month.
--
-- Formulas confirmed from workbook 56. SM_DM Apr-26.xlsx, sheet Customer CON,
-- cells G5/H5/I5 (see docs/customer_con_formula_findings.md).
--
-- Confirmed Excel formulas (row 5 = CISCO):
--
--   Mix   = IFERROR( (E5 - L5) * B5 / $B$312, 0 )
--   Vol   = IFERROR( (B5/$B$312 - K5/$K$312) * (L5 - $L$312), 0 )
--   Total = G5 + H5
--
-- Where:
--   E5  = current customer SM%                  (current_consol_sm_pct)
--   L5  = prior customer SM%                    (prior_consol_sm_pct)
--   B5  = current customer SP Ext US$           (sp_ext_usd)
--   K5  = prior customer SP Ext US$             (prior_sp_ext_usd)
--   $B$312 = grand total current SP Ext US$     (grand_total_current_revenue)
--   $K$312 = grand total prior SP Ext US$       (grand_total_prior_revenue)
--   $L$312 = grand total prior SM%              (grand_total_prior_sm_pct)
--
-- Excel IFERROR behaviour:
--   Mix/Vol return 0 when the customer has no prior-period data (K5="" or L5="").
--   This is replicated via LEFT JOIN + explicit 0 fallback below.
--
-- Parameters (SQLMesh variables):
--   report_month  — YYYY-MM string, e.g. "2026-04" (default)
--
-- The @report_yyyymm() and @prior_yyyymm(1) macros convert report_month to
-- integer YYYYMM values used to filter mart_customer_con_monthly.

MODEL (
  name    main.mart_customer_con_bridge,
  kind    VIEW,
  dialect duckdb,
  description 'Mix/Vol/Total margin bridge for CON, current month vs prior month'
);

-- Phase 9 adaptation: source was reporting_automation.mart_customer_con_monthly
-- on a per-month SQLMesh DB; new source is main.mart_customer_con_monthly,
-- which itself reads from main.fact_revenue_adjusted (all periods).
-- Kind FULL on the per-month DB becomes VIEW on the warehouse — the
-- comparison is cheap and re-evaluated lazily per @period.

WITH current_month AS (
  SELECT *
  FROM main.mart_customer_con_monthly
  WHERE inv_yyyymm = @report_yyyymm()
),

prior_month AS (
  SELECT *
  FROM main.mart_customer_con_monthly
  WHERE inv_yyyymm = @prior_yyyymm(1)
),

-- Grand totals computed from the full customer populations, not from the joined
-- subset. This ensures the denominator matches $B$312 and $K$312 in the workbook.
current_totals AS (
  SELECT
    SUM(sp_ext_usd)       AS grand_total_current_revenue,
    SUM(consol_sm_dollar) AS grand_total_current_sm_dollar,
    CASE
      WHEN SUM(sp_ext_usd) = 0 OR SUM(sp_ext_usd) IS NULL THEN NULL
      ELSE SUM(consol_sm_dollar) / SUM(sp_ext_usd)
    END                   AS grand_total_current_sm_pct
  FROM current_month
),

prior_totals AS (
  -- $K$312 and $L$312 in the workbook
  SELECT
    SUM(sp_ext_usd)       AS grand_total_prior_revenue,
    SUM(consol_sm_dollar) AS grand_total_prior_sm_dollar,
    CASE
      WHEN SUM(sp_ext_usd) = 0 OR SUM(sp_ext_usd) IS NULL THEN NULL
      ELSE SUM(consol_sm_dollar) / SUM(sp_ext_usd)
    END                   AS grand_total_prior_sm_pct
  FROM prior_month
),

bridge AS (
  SELECT
    c.inv_yyyymm              AS report_yyyymm,
    @prior_yyyymm(1)          AS prior_yyyymm,
    c.end_cust,
    c.item_group,

    -- ── Current month ────────────────────────────────────────────────────────
    c.sp_ext_usd,
    c.consol_sm_dollar,
    c.dm_dollar,
    c.consol_sm_pct,
    c.dm_pct,

    -- ── Prior month (NULL when customer absent from prior period) ─────────────
    p.sp_ext_usd              AS prior_sp_ext_usd,
    p.consol_sm_pct           AS prior_consol_sm_pct,
    p.dm_pct                  AS prior_dm_pct,

    -- ── Grand totals (constants for this report month) ───────────────────────
    ct.grand_total_current_revenue,
    ct.grand_total_current_sm_pct,
    pt.grand_total_prior_revenue,
    pt.grand_total_prior_sm_pct,

    -- ── Mix ──────────────────────────────────────────────────────────────────
    -- Excel: IFERROR((E5-L5)*B5/$B$312, 0)
    -- Returns 0 when: no prior data for customer (L5=""), or total revenue = 0.
    CASE
      WHEN ct.grand_total_current_revenue = 0
        OR ct.grand_total_current_revenue IS NULL THEN 0
      WHEN p.end_cust IS NULL THEN 0   -- IFERROR: L5="" → returns 0
      ELSE (c.consol_sm_pct - p.consol_sm_pct)
            * c.sp_ext_usd
            / ct.grand_total_current_revenue
    END AS mix,

    -- ── Vol ──────────────────────────────────────────────────────────────────
    -- Excel: IFERROR((B5/$B$312 - K5/$K$312)*(L5-$L$312), 0)
    -- Returns 0 when: no prior data for customer (K5="" or L5=""),
    -- or either grand total = 0.
    CASE
      WHEN ct.grand_total_current_revenue = 0
        OR ct.grand_total_current_revenue IS NULL THEN 0
      WHEN pt.grand_total_prior_revenue = 0
        OR pt.grand_total_prior_revenue IS NULL THEN 0
      WHEN p.end_cust IS NULL THEN 0   -- IFERROR: K5="" and L5="" → returns 0
      ELSE (
              c.sp_ext_usd / ct.grand_total_current_revenue
              - p.sp_ext_usd / pt.grand_total_prior_revenue
           )
           * (p.consol_sm_pct - pt.grand_total_prior_sm_pct)
    END AS vol

  FROM current_month c
  CROSS JOIN current_totals ct
  CROSS JOIN prior_totals pt
  LEFT JOIN prior_month p ON c.end_cust = p.end_cust
)

SELECT
  *,
  mix + vol AS total
FROM bridge
