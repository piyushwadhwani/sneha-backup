# Design Decisions

This document records all significant architectural decisions for the reporting automation pipeline.  It is intended for developers and future AI coding agents who need to understand why the system is built the way it is.

---

## Fixed Technology Choices

| Technology | Version | Role |
|------------|---------|------|
| Python | 3.10+ | Pipeline orchestration, CLI, file handling |
| SQLMesh | ≥0.16.0 (tested on 0.234.x) | SQL model management, dependency resolution |
| DuckDB | ≥0.10.0 (tested on 1.5.x) | Local analytical SQL engine |
| Polars | ≥0.20.0 | File preparation: Excel → Parquet |
| openpyxl | ≥3.1.0 | Excel report generation |
| Click | ≥8.1.0 | CLI framework |
| PyArrow | ≥15.0.0 | Parquet I/O |

**Do not add**: dbt, Fabric, Power Query Dataflows, cloud services, Airflow, Dagster (unless explicitly requested), Docker (unless already required), Spark, Pandas for new code.

---

## Why SQLMesh?

**Problem**: The legacy `transform.py` was a 700-line Python file with inline DuckDB SQL strings.  This made it hard to:
- Track what changed month-to-month
- Test individual transformation steps
- Understand column lineage
- Add new datasets without modifying a monolithic file

**Decision**: Use SQLMesh to manage SQL models as individual files with explicit dependency declarations.

**Benefits**:
- Each transformation step is a named, readable SQL file
- SQLMesh resolves execution order automatically from `FROM` references
- Variables (`@VARIABLE_NAME`) make paths and parameters injectable at runtime
- SQL tests (`tests/*.sql`) run as part of the plan
- The model layer architecture (staging → intermediate → mart) enforces separation of concerns

**Why not dbt?**: SQLMesh is dbt-compatible but works better with DuckDB and does not require a separate profile file.  It also has a Python API that is easier to integrate with the existing `run.py` workflow.

---

## Why DuckDB?

**Problem**: The pipeline processes monthly batches of structured data (Excel files, 10K–1M rows per dataset).  It needs fast analytical SQL with no server setup.

**Decision**: Use DuckDB as the local in-process analytical engine.

**Benefits**:
- Zero-configuration: no server, no network, no credentials
- Reads Parquet natively (our prepared data format)
- Supports window functions, CTEs, all standard analytical SQL
- Month-specific database files make each run isolated and reproducible
- The SQLMesh gateway uses DuckDB, so the model execution and the result inspection use the same connection

**Database file location**: `data/transform/YYYY/MM/sqlmesh.db`
Each month gets its own isolated database.  Delete this file to force a full re-run.

---

## Why Polars (only for preparation)?

**Problem**: Reading Excel files directly in DuckDB requires the `excel` extension, which has edge cases (encoding, merged cells, mixed types, header row detection).  Column names in source files are often messy (spaces, mixed case, special characters).

**Decision**: Use Polars in `prepare_data.py` as a preparation layer that reads Excel and writes clean Parquet.

**Polars responsibilities** (strictly limited):
1. Read Excel files with `pl.read_excel()`
2. Rename columns to lowercase snake_case
3. Trim string whitespace
4. Write Parquet to `data/prepared/YYYY/MM/`

**SQLMesh then reads the clean Parquet** with no Excel-specific extensions needed.

**Why not Pandas?**: Polars is faster, has a cleaner API for column renaming, and avoids the implicit type coercion issues that Pandas has with Excel data.  Pandas is still used in `validate.py` for schema checking (existing code, not changed).

**Do NOT use Polars for**: business joins, enrichment, aggregations, or any logic that belongs in SQL.  If you find yourself writing a complex Polars pipeline, move that logic to a SQLMesh model instead.

---

## Why `src/run.py` remains the main entry point

The CLI workflow (`run.py promote`, `run.py run`, `run.py finalize`) is what users interact with.  Changing the user-facing interface would break existing scripts, documentation, and user habits.

`run.py` imports `run_transform` from `run_sqlmesh.py` (via a try/except that falls back to `transform.py` if SQLMesh is unavailable).  This means:
- The user experience is unchanged
- The backend can be updated (SQLMesh vs legacy DuckDB) without touching `run.py`
- If SQLMesh fails to import, the legacy transform still works

**Do not** move pipeline orchestration logic into SQLMesh, Dagster, or any other scheduler without a separate CLI shim that preserves the existing command names.

---

## Why Staging / Intermediate / Marts layering is mandatory

This three-layer architecture is enforced because:

1. **Debugging**: When something is wrong in `curated_revenue`, you check `revenue_enriched` first (did the join produce the right rows?), then `stg_revenue` (did the source data load correctly?).  Without layers, you cannot isolate problems.

2. **Reusability**: `revenue_enriched` is used by both `curated_revenue` and potentially future models.  If business logic is duplicated in multiple places, changes to the FX rate must be updated everywhere.

3. **Testability**: SQL tests reference stable model names.  If the model layers are bypassed, tests become meaningless.

4. **Auditability**: Each layer has a clear contract.  Staging models never do joins.  Intermediate models never format for Excel.  Marts are never rebuilt in Python.

**Naming convention** (enforced):
| Prefix | Layer | Purpose |
|--------|-------|---------|
| `stg_` | Staging | Raw source, typed and null-cleaned |
| `map_` | Staging | Mapping/lookup tables |
| `*_enriched` | Intermediate | Joined source + mappings |
| `curated_` | Mart | Final month output |
| `*_by_*` | Mart | Monthly summary grouped by dimension |
| `*_summary` | Mart | Monthly aggregate summary |
| `*_qc` | Mart | Data quality / reconciliation check |
| `item_group_qc` | Mart | Item group mapping QC (HSIO pipeline) |

---

## What not to change

| Item | Why |
|------|-----|
| `src/run.py` command names | User workflow depends on them |
| `src/export.py` table name expectations | `_CURATED_TABLES = ["curated_revenue", "curated_backlog", "curated_gl"]` |
| `TransformResult` structure in `transform.py` | `export.py` and `report.py` depend on `.con`, `.table_names`, `.row_counts`, `.warnings`, `.control_totals` |
| Monthly folder convention (`YYYY/MM/`) | Cumulative logic reads from `data/finalized/YYYY/MM/` |
| Mapping file names in `mappings/current/` | `prepare_data.py` and `validate.py` look for specific filenames |
| SQLMesh schema name `reporting_automation` | All model names use this prefix; changing it requires updating all SQL files |

---

## Common mistakes to avoid

**Mistake 1: Adding business logic to staging models**
Staging models must only read, type-cast, and null-normalise.  Do not add joins, filters, or calculations to `stg_revenue.sql`.  Add them to an intermediate or mart model.

**Mistake 2: Duplicating transformation logic in Python and SQL**
If a calculation exists in a SQLMesh model, do not also implement it in Python.  The SQL version wins.  Python is only for orchestration, file I/O, and the Polars preparation step.

**Mistake 3: Hardcoding the report month in SQL**
All month-specific filtering must use the `@report_month` variable.  Never write `WHERE date >= '2026-05-01'` in a model.

**Mistake 4: Reading Excel files directly in SQLMesh models**
All staging models read from Parquet (prepared by `prepare_data.py`).  Do not add `FROM read_xlsx(...)` to new models.  If you need to read a new Excel file, add it to `prepare_data.py` first.

**Mistake 5: Using OS environment variables for SQLMesh variables**
All SQLMesh variables are passed via the `Config` object in `run_sqlmesh.py`.  Do not use `os.environ["RAW_REVENUE_PATH"] = ...`.  This pollutes the process environment and makes multi-month runs unreliable.

**Mistake 6: Adding new columns to curated models without updating export.py**
The `export.py` file exports curated tables by name.  If you add a new curated table (e.g. `curated_cost`), you must also add it to `_CURATED_TABLES` in `export.py` or it will not be exported.

**Mistake 7: Running SQLMesh with `skip_tests=True` as a default**
The SQL tests in `tests/*.sql` are there to catch data quality problems early.  Only skip tests when explicitly debugging model SQL (not during production runs).

---

## Acceptance criteria for future changes

A change is acceptable only if:

1. `python src/run.py promote` and `python src/run.py run` still work end-to-end.
2. No new business logic is added to `run.py`, `export.py`, or `report.py` unless it cannot live anywhere else.
3. New SQLMesh models have a `MODEL (name reporting_automation.model_name, kind FULL, dialect duckdb, description '...')` block.
4. New models read from `@PREPARED_*_PATH` variables, not from `read_xlsx()`.
5. New models in staging do not contain JOINs.
6. New models in intermediate do not contain report-only formatting.
7. Any new variable is added to both `_build_sm_variables()` in `run_sqlmesh.py` AND the `variables:` section of `sqlmesh.yml` (as a default for CLI usage).
8. SQL tests exist for any new curated output model.
9. `docs/pipeline.md` is updated if the pipeline steps change.
10. No hardcoded paths, months, or column names appear in SQL models.

---

## Assumptions documented

1. **Column name normalisation**: `prepare_data.py` lowercases all column names using the same regex as `transform.py`'s `_sanitize_column_name()`.  This means column names in SQLMesh models must match the normalised names (e.g., `customer_code`, not `Customer Code`).

2. **Site mapping currency**: The `map_site.sql` model uses `COALESCE(reporting_currency, currency, 'USD')`.  If neither column exists in the mapping file, all sites default to USD.  This is intentional (same as legacy `transform.py`).

3. **Item group mapping is optional**: If `ItemGroupMapping.xlsx` is not present in the snapshot, `prepare_data.py` skips it (with a warning) and the `map_item_group` model will fail.  The HSIOCFC/HSIOCHN pipeline should not run if this file is missing.

4. **DuckDB file mode**: `run_sqlmesh.py` opens the DuckDB file with `read_only=False` after SQLMesh closes its connection.  If SQLMesh does not cleanly release the file lock, this may fail.  In that case, SQLMesh's `ctx.close()` should ensure the connection is released before `duckdb.connect()` is called.

5. **cumulative tables**: YTD aggregation (`build_cumulative_tables` from `transform.py`) is still implemented in Python, reading finalized Parquet files.  This is intentional: SQLMesh models do not read from `data/finalized/` to avoid coupling the SQLMesh layer to the finalization workflow.

---

## TODOs (actionable, not vague)

- [ ] Add `map_item_group` optional-file handling: if `item_group_mapping.parquet` does not exist, `map_item_group.sql` should return an empty result set instead of failing.  This requires either a Python guard in `run_sqlmesh.py` that creates an empty parquet, or a model change.
- [ ] Add `curated_revenue` grain test: assert uniqueness on `(order_number, date)` — currently only in `revenue_enriched`'s comment.
- [ ] Add a `gl_not_null.sql` test for `curated_gl`.
- [ ] Consider adding `curated_cost` or `curated_margin` models once cost data is available.
- [ ] The `report.py` Excel report population is still driven by `export_result` column names; verify these match the new `curated_revenue` schema (fiscal_quarter, fiscal_year added).
- [ ] `prepare_data.py` uses `polars.read_excel()` which requires the `fastexcel` optional dependency.  Add `polars[xlsx2csv]` or `fastexcel` to requirements.txt if installation issues arise.
