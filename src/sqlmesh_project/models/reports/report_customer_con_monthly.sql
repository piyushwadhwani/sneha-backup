-- Report model: report_customer_con_monthly
--
-- Phase 12 starter report.  Surfaces Phase 9's mart_customer_con_monthly
-- as a per-period report by adding a report_period column (the inv_yyyymm
-- mapped back to 'YYYY-MM' form so the framework's default per-period
-- filter works).
--
-- Source: main.mart_customer_con_monthly (item_group = 'CON' aggregations).
-- Kind: VIEW.

MODEL (
  name main.report_customer_con_monthly,
  kind VIEW,
  dialect duckdb,
  description 'CON item group monthly rollup, exposed per report_period'
);

SELECT
  -- inv_yyyymm is INTEGER YYYYMM; map to 'YYYY-MM' for the framework filter.
  -- Use FLOOR/integer-div to avoid DuckDB's float division for the year part.
  CAST(CAST(inv_yyyymm AS INTEGER) // 100 AS VARCHAR) || '-'
    || LPAD(CAST(CAST(inv_yyyymm AS INTEGER) % 100 AS VARCHAR), 2, '0')
                                                       AS report_period,
  inv_yyyymm,
  end_cust,
  item_group,
  sp_ext_usd,
  consol_sm_dollar,
  dm_dollar,
  consol_sm_pct,
  dm_pct
FROM main.mart_customer_con_monthly
ORDER BY report_period, sp_ext_usd DESC NULLS LAST
