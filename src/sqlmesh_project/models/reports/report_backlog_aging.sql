-- Report model: report_backlog_aging
--
-- Phase 12 starter report.  Backlog bucketed by age in months between the
-- report_period and due_yyyymm.  Demonstrates CASE expression bucketing.
--
-- Source: main.fact_backlog.
-- Kind: VIEW.

MODEL (
  name main.report_backlog_aging,
  kind VIEW,
  dialect duckdb,
  description 'Backlog by aging bucket (months from period to due date)'
);

WITH parsed AS (
  SELECT
    report_period,
    end_cust,
    item_group,
    backlog_qty,
    ext_backlog_val_usd,
    -- Compute months_to_due = (due_year * 12 + due_month) - (period_year * 12 + period_month).
    CASE
      WHEN due_yyyymm IS NULL OR LENGTH(due_yyyymm) < 6 THEN NULL
      ELSE
        (TRY_CAST(SUBSTR(due_yyyymm, 1, 4) AS INTEGER) * 12
         + TRY_CAST(SUBSTR(due_yyyymm, 5, 2) AS INTEGER))
        -
        (TRY_CAST(SUBSTR(report_period, 1, 4) AS INTEGER) * 12
         + TRY_CAST(SUBSTR(report_period, 6, 2) AS INTEGER))
    END AS months_to_due
  FROM main.fact_backlog
),
bucketed AS (
  SELECT
    report_period,
    end_cust,
    item_group,
    backlog_qty,
    ext_backlog_val_usd,
    CASE
      WHEN months_to_due IS NULL                 THEN 'Unknown'
      WHEN months_to_due < 0                     THEN 'Past Due'
      WHEN months_to_due = 0                     THEN 'Current Month'
      WHEN months_to_due BETWEEN 1 AND 3         THEN '1-3 Months'
      WHEN months_to_due BETWEEN 4 AND 6         THEN '4-6 Months'
      WHEN months_to_due BETWEEN 7 AND 12        THEN '7-12 Months'
      ELSE                                            '12+ Months'
    END AS aging_bucket
  FROM parsed
)
SELECT
  report_period,
  aging_bucket,
  end_cust,
  item_group,
  COUNT(*)                                AS line_count,
  SUM(backlog_qty)                        AS backlog_qty,
  SUM(ext_backlog_val_usd)                AS backlog_val_usd
FROM bucketed
GROUP BY report_period, aging_bucket, end_cust, item_group
ORDER BY report_period, aging_bucket, backlog_val_usd DESC NULLS LAST
