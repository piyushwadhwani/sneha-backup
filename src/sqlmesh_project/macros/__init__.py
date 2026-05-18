"""SQLMesh macros for the warehouse-backed reporting-automation pipeline.

All input sources now live inside the same warehouse DuckDB:
  - `raw_revenue`, `raw_backlog`, `raw_gl`, `raw_misship`, `raw_item_cost`
    are tables registered by src/run_sqlmesh.py before each plan() invocation.
    Every row carries `report_period` (VARCHAR 'YYYY-MM').
  - `dim_*_mapping` tables hold SCD-2 mapping history.

There is no more @prepared_path / @misship_ledger_select / @ytd_* macros - the
old parquet+macro indirection is gone.  Models reference variables via the
SQLMesh `@period` / `@period_yyyymm` / `@period_start` placeholders that
src/run_sqlmesh.py overrides per plan() call.
"""
