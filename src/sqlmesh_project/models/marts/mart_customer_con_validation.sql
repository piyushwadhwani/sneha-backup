-- Mart model: mart_customer_con_validation
--
-- Purpose: validates mart_customer_con_monthly against the source mart_sqldb
-- for the current report month.
--
-- Validation checks:
--   A. SP Ext US$ tie-out (source vs mart)
--   B. Consol SM$ tie-out
--   C. DM$ tie-out
--   D. Grand total SM% and DM% checks
--   E. Data quality: blank/null end_cust, zero-revenue customers, missing months
--
-- Output: zero rows = pass. Non-zero rows = items requiring inspection.
-- Follows the existing validation_* naming convention in this repo.
--
-- Parameters: report_month variable (same as all other CON marts).

MODEL (
  name    main.validation_customer_con,
  kind    VIEW,
  dialect duckdb,
  description 'Validation checks for mart_customer_con_monthly vs source fact_revenue_adjusted'
);

-- Phase 9 adaptation:
--   * mart_sqldb (source) -> main.fact_revenue_adjusted
--   * mart_customer_con_monthly -> main.mart_customer_con_monthly
--   * inv_yyyymm in fact_revenue_adjusted is VARCHAR; the @report_yyyymm()
--     macro returns INTEGER, so we cast on the comparison side.
--   * Kind FULL -> VIEW (cheap, re-evaluated per @period).

-- ── A/B/C: Dollar tie-out by customer ─────────────────────────────────────────
WITH source_agg AS (
  SELECT
    UPPER(TRIM(end_cust)) AS end_cust,
    SUM(ext_inv_val)      AS source_sp_ext_usd,
    SUM(consol_sm_usd)    AS source_consol_sm_dollar,
    SUM(dm_usd)           AS source_dm_dollar
  FROM main.fact_revenue_adjusted
  WHERE item_group = 'CON'
    AND TRY_CAST(inv_yyyymm AS INTEGER) = @report_yyyymm()
  GROUP BY UPPER(TRIM(end_cust))
),

mart_agg AS (
  SELECT
    end_cust,
    sp_ext_usd            AS mart_sp_ext_usd,
    consol_sm_dollar      AS mart_consol_sm_dollar,
    dm_dollar             AS mart_dm_dollar,
    consol_sm_pct         AS mart_consol_sm_pct,
    dm_pct                AS mart_dm_pct
  FROM main.mart_customer_con_monthly
  WHERE inv_yyyymm = @report_yyyymm()
),

customer_diff AS (
  SELECT
    COALESCE(s.end_cust, m.end_cust) AS end_cust,
    'sp_ext_usd'                     AS field_name,
    m.mart_sp_ext_usd                AS mart_value,
    s.source_sp_ext_usd              AS source_value,
    COALESCE(m.mart_sp_ext_usd, 0)
      - COALESCE(s.source_sp_ext_usd, 0) AS difference,
    ABS(COALESCE(m.mart_sp_ext_usd, 0)
      - COALESCE(s.source_sp_ext_usd, 0)) AS abs_difference,
    CASE
      WHEN ABS(COALESCE(m.mart_sp_ext_usd, 0)
               - COALESCE(s.source_sp_ext_usd, 0)) < 0.01 THEN 'PASS'
      ELSE 'FAIL'
    END                              AS status
  FROM source_agg s
  FULL OUTER JOIN mart_agg m ON s.end_cust = m.end_cust

  UNION ALL

  SELECT
    COALESCE(s.end_cust, m.end_cust),
    'consol_sm_dollar',
    m.mart_consol_sm_dollar,
    s.source_consol_sm_dollar,
    COALESCE(m.mart_consol_sm_dollar, 0) - COALESCE(s.source_consol_sm_dollar, 0),
    ABS(COALESCE(m.mart_consol_sm_dollar, 0) - COALESCE(s.source_consol_sm_dollar, 0)),
    CASE
      WHEN ABS(COALESCE(m.mart_consol_sm_dollar, 0)
               - COALESCE(s.source_consol_sm_dollar, 0)) < 0.01 THEN 'PASS'
      ELSE 'FAIL'
    END
  FROM source_agg s
  FULL OUTER JOIN mart_agg m ON s.end_cust = m.end_cust

  UNION ALL

  SELECT
    COALESCE(s.end_cust, m.end_cust),
    'dm_dollar',
    m.mart_dm_dollar,
    s.source_dm_dollar,
    COALESCE(m.mart_dm_dollar, 0) - COALESCE(s.source_dm_dollar, 0),
    ABS(COALESCE(m.mart_dm_dollar, 0) - COALESCE(s.source_dm_dollar, 0)),
    CASE
      WHEN ABS(COALESCE(m.mart_dm_dollar, 0) - COALESCE(s.source_dm_dollar, 0)) < 0.01 THEN 'PASS'
      ELSE 'FAIL'
    END
  FROM source_agg s
  FULL OUTER JOIN mart_agg m ON s.end_cust = m.end_cust
),

-- ── D: Grand total percentage checks ─────────────────────────────────────────
grand_total_check AS (
  SELECT
    'GRAND_TOTAL'      AS end_cust,
    'grand_sm_pct'     AS field_name,
    -- mart: computed from aggregate dollars
    SUM(mart_consol_sm_dollar) / NULLIF(SUM(mart_sp_ext_usd), 0) AS mart_value,
    -- source: direct from mart_sqldb
    (
      SELECT SUM(consol_sm_usd) / NULLIF(SUM(ext_inv_val), 0)
      FROM main.fact_revenue_adjusted
      WHERE item_group = 'CON' AND TRY_CAST(inv_yyyymm AS INTEGER) = @report_yyyymm()
    )                  AS source_value,
    NULL :: DOUBLE     AS difference,
    NULL :: DOUBLE     AS abs_difference,
    CASE
      WHEN ABS(
        COALESCE(SUM(mart_consol_sm_dollar) / NULLIF(SUM(mart_sp_ext_usd), 0), 0)
        - COALESCE((
            SELECT SUM(consol_sm_usd) / NULLIF(SUM(ext_inv_val), 0)
            FROM main.fact_revenue_adjusted
            WHERE item_group = 'CON' AND TRY_CAST(inv_yyyymm AS INTEGER) = @report_yyyymm()
          ), 0)
      ) < 0.000001 THEN 'PASS'
      ELSE 'FAIL'
    END                AS status
  FROM mart_agg

  UNION ALL

  SELECT
    'GRAND_TOTAL',
    'grand_dm_pct',
    SUM(mart_dm_dollar) / NULLIF(SUM(mart_sp_ext_usd), 0),
    (
      SELECT SUM(dm_usd) / NULLIF(SUM(ext_inv_val), 0)
      FROM main.fact_revenue_adjusted
      WHERE item_group = 'CON' AND TRY_CAST(inv_yyyymm AS INTEGER) = @report_yyyymm()
    ),
    NULL :: DOUBLE,
    NULL :: DOUBLE,
    CASE
      WHEN ABS(
        COALESCE(SUM(mart_dm_dollar) / NULLIF(SUM(mart_sp_ext_usd), 0), 0)
        - COALESCE((
            SELECT SUM(dm_usd) / NULLIF(SUM(ext_inv_val), 0)
            FROM main.fact_revenue_adjusted
            WHERE item_group = 'CON' AND TRY_CAST(inv_yyyymm AS INTEGER) = @report_yyyymm()
          ), 0)
      ) < 0.000001 THEN 'PASS'
      ELSE 'FAIL'
    END
  FROM mart_agg
),

-- ── E: Data quality checks ─────────────────────────────────────────────────────
data_quality AS (
  SELECT
    'DATA_QUALITY'                AS end_cust,
    check_name                    AS field_name,
    CAST(check_value AS DOUBLE)   AS mart_value,
    0.0                           AS source_value,
    CAST(check_value AS DOUBLE)   AS difference,
    CAST(check_value AS DOUBLE)   AS abs_difference,
    CASE WHEN check_value = 0 THEN 'PASS' ELSE 'FAIL' END AS status
  FROM (
    SELECT 'blank_end_cust_count' AS check_name,
      COUNT(*) AS check_value
    FROM main.fact_revenue_adjusted
    WHERE item_group = 'CON'
      AND TRY_CAST(inv_yyyymm AS INTEGER) = @report_yyyymm()
      AND (end_cust IS NULL OR TRIM(end_cust) = '')

    UNION ALL

    SELECT 'zero_revenue_customer_count',
      COUNT(*)
    FROM main.mart_customer_con_monthly
    WHERE inv_yyyymm = @report_yyyymm()
      AND (sp_ext_usd = 0 OR sp_ext_usd IS NULL)

    UNION ALL

    -- Customers in monthly mart but absent from source (should never happen)
    SELECT 'mart_customers_not_in_source',
      COUNT(DISTINCT m.end_cust)
    FROM main.mart_customer_con_monthly m
    LEFT JOIN (
      SELECT DISTINCT TRIM(end_cust) AS end_cust
      FROM main.fact_revenue_adjusted
      WHERE item_group = 'CON' AND TRY_CAST(inv_yyyymm AS INTEGER) = @report_yyyymm()
    ) s ON m.end_cust = s.end_cust
    WHERE m.inv_yyyymm = @report_yyyymm()
      AND s.end_cust IS NULL
  ) checks
)

-- Final union: only FAIL rows are surfaced (empty result = all checks pass).
SELECT * FROM customer_diff   WHERE status = 'FAIL'
UNION ALL
SELECT * FROM grand_total_check WHERE status = 'FAIL'
UNION ALL
SELECT * FROM data_quality    WHERE status = 'FAIL'

ORDER BY end_cust, field_name
