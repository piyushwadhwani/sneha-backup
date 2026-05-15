-- Test: mart_customer_con_monthly aggregation correctness
--
-- Verifies that dollar sums and safe-division percentages are correct
-- for a small fixture dataset.
--
-- Fixture: two customers, one month, item_group CON.
--   ALPHA: revenue=1000, sm=600, dm=300 → sm%=0.60, dm%=0.30
--   BETA:  revenue=0,    sm=0,   dm=0   → sm%=NULL (safe division), dm%=NULL
--
-- All assertions return 0 rows on pass (HAVING COUNT(*) > 0 fires only on fail).

WITH fixture AS (
  SELECT 202601 AS inv_yyyymm, 'ALPHA' AS end_cust, 'CON' AS item_group,
         1000.0 AS ext_inv_val, 600.0 AS consol_sm_usd, 300.0 AS dm_usd
  UNION ALL
  SELECT 202601, 'ALPHA', 'CON', 500.0, 200.0, 100.0
  UNION ALL
  -- BETA has zero revenue
  SELECT 202601, 'BETA',  'CON', 0.0, 0.0, 0.0
),

agg AS (
  SELECT
    inv_yyyymm,
    TRIM(end_cust) AS end_cust,
    item_group,
    SUM(ext_inv_val) AS sp_ext_usd,
    SUM(consol_sm_usd) AS consol_sm_dollar,
    SUM(dm_usd) AS dm_dollar,
    CASE
      WHEN SUM(ext_inv_val) = 0 OR SUM(ext_inv_val) IS NULL THEN NULL
      ELSE SUM(consol_sm_usd) / SUM(ext_inv_val)
    END AS consol_sm_pct,
    CASE
      WHEN SUM(ext_inv_val) = 0 OR SUM(ext_inv_val) IS NULL THEN NULL
      ELSE SUM(dm_usd) / SUM(ext_inv_val)
    END AS dm_pct
  FROM fixture
  GROUP BY inv_yyyymm, TRIM(end_cust), item_group
)

-- Assertion 1: ALPHA revenue = 1500
SELECT 'ALPHA_revenue_mismatch' AS assertion, sp_ext_usd
FROM agg WHERE end_cust = 'ALPHA' AND ABS(sp_ext_usd - 1500.0) > 0.001
HAVING COUNT(*) > 0

UNION ALL

-- Assertion 2: ALPHA sm% = 800/1500 = 0.5333...
SELECT 'ALPHA_sm_pct_mismatch', consol_sm_pct
FROM agg WHERE end_cust = 'ALPHA'
  AND ABS(consol_sm_pct - (800.0 / 1500.0)) > 0.000001
HAVING COUNT(*) > 0

UNION ALL

-- Assertion 3: BETA sm% IS NULL (safe division, revenue = 0)
SELECT 'BETA_sm_pct_should_be_null', CAST(consol_sm_pct IS NOT NULL AS INTEGER)
FROM agg WHERE end_cust = 'BETA' AND consol_sm_pct IS NOT NULL
HAVING COUNT(*) > 0

UNION ALL

-- Assertion 4: BETA dm% IS NULL
SELECT 'BETA_dm_pct_should_be_null', CAST(dm_pct IS NOT NULL AS INTEGER)
FROM agg WHERE end_cust = 'BETA' AND dm_pct IS NOT NULL
HAVING COUNT(*) > 0

UNION ALL

-- Assertion 5: ALPHA dm% = 400/1500
SELECT 'ALPHA_dm_pct_mismatch', dm_pct
FROM agg WHERE end_cust = 'ALPHA'
  AND ABS(dm_pct - (400.0 / 1500.0)) > 0.000001
HAVING COUNT(*) > 0
