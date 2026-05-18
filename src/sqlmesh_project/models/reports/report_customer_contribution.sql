-- Report model: report_customer_contribution
--
-- Phase 12 starter report.  Top-N customers per period ranked by revenue,
-- with cumulative contribution % via window functions.
--
-- Pattern exercised: WINDOW (RANK, SUM OVER ORDER BY) + ratio_to_report.
-- Source: main.fact_revenue_adjusted.
-- Kind: VIEW — ranking is recomputed lazily on every SELECT.

MODEL (
  name main.report_customer_contribution,
  kind VIEW,
  dialect duckdb,
  description 'Top customers per period with cumulative contribution %'
);

WITH agg AS (
  SELECT
    report_period,
    end_cust,
    oem_re,
    channel,
    SUM(ext_inv_val) AS revenue_usd,
    SUM(ext_gm)      AS margin_usd
  FROM main.fact_revenue_adjusted
  GROUP BY report_period, end_cust, oem_re, channel
),
ranked AS (
  SELECT
    a.*,
    RANK() OVER (PARTITION BY report_period
                 ORDER BY revenue_usd DESC NULLS LAST) AS revenue_rank,
    SUM(revenue_usd) OVER (PARTITION BY report_period
                           ORDER BY revenue_usd DESC NULLS LAST
                           ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
                                                       AS cumulative_revenue_usd,
    SUM(revenue_usd) OVER (PARTITION BY report_period) AS period_total_usd
  FROM agg a
)
SELECT
  report_period,
  revenue_rank,
  end_cust,
  oem_re,
  channel,
  revenue_usd,
  margin_usd,
  CASE
    WHEN period_total_usd = 0 OR period_total_usd IS NULL THEN NULL
    ELSE revenue_usd / period_total_usd
  END                                       AS share_of_period_pct,
  CASE
    WHEN period_total_usd = 0 OR period_total_usd IS NULL THEN NULL
    ELSE cumulative_revenue_usd / period_total_usd
  END                                       AS cumulative_share_pct
FROM ranked
ORDER BY report_period, revenue_rank
