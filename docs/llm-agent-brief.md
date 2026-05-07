# LLM Agent Brief — Reporting Automation Pipeline

Read this file **before making any changes** to this codebase.  It tells you exactly how this project is structured, what the rules are, and how to avoid the most common mistakes.

---

## Project Summary

This is a **monthly financial reporting automation pipeline** for QAD ERP data.

It does one thing: take raw Excel exports from QAD (Revenue, Order Backlog, GL Transactions) plus mapping workbooks (customer/account/item/site), run transformations, and produce a formatted Excel report plus clean Parquet/CSV data files.

It runs locally on a single machine.  No cloud.  No server.  No scheduler.  The user triggers it from a CLI menu.

---

## Current Architecture

```
User runs: python src/run.py run
                │
                ▼
          run_sqlmesh_transform()   ← src/run_sqlmesh.py
                │
          ┌─────┴──────────────────────────────────────────┐
          │                                                 │
          ▼  Step 1                                         │
   prepare_data.prepare()                                   │
   (Polars: Excel → Parquet)                                │
   → data/prepared/YYYY/MM/                                 │
          │                                                 │
          ▼  Step 2                                         │
   SQLMesh Context.plan(auto_apply=True)                    │
   (DuckDB file: data/transform/YYYY/MM/sqlmesh.db)         │
          │                                                 │
          │  Models run in dependency order:                │
          │    staging → intermediate → marts               │
          │                                                 │
          ▼  Step 3                                         │
   duckdb.connect(db_path)                                  │
   + create plain-name views                                │
   + build cumulative (YTD) tables                          │
   → return TransformResult(con=..., table_names=..., ...)  │
          │                                                 │
          └────────────────────────────────────────────────┘
                │
                ▼
          run_export()              ← src/export.py
          (COPY curated_* TO parquet/CSV)
                │
                ▼
          run_report()              ← src/report.py
          (populate Excel template)
                │
                ▼
          write_manifest()          ← src/manifest.py
```

### Model layers (src/sqlmesh_project/models/)

```
staging/
  stg_revenue.sql            ← read PREPARED_REVENUE_PATH parquet
  stg_backlog.sql            ← read PREPARED_BACKLOG_PATH parquet
  stg_gl.sql                 ← read PREPARED_GL_PATH parquet
  stg_hsiocfc_revenue.sql    ← read HSIOCFC_REVENUE_PATH parquet (optional)
  stg_hsiochn_revenue.sql    ← read HSIOCHN_REVENUE_PATH parquet (optional)
  map_customer.sql           ← read PREPARED_CUSTOMER_MAPPING_PATH parquet
  map_account.sql            ← read PREPARED_ACCOUNT_MAPPING_PATH parquet
  map_item.sql               ← read PREPARED_ITEM_MAPPING_PATH parquet
  map_site.sql               ← read PREPARED_SITE_MAPPING_PATH parquet
  map_item_group.sql         ← read PREPARED_ITEM_GROUP_MAPPING_PATH parquet

intermediate/
  revenue_enriched.sql       ← stg_revenue + map_customer + map_item + map_site
  backlog_enriched.sql       ← stg_backlog + map_customer + map_item + map_site
  gl_enriched.sql            ← stg_gl + map_account
  revenue_item_group_enriched.sql  ← stg_hsiocfc + stg_hsiochn + map_item_group

marts/
  curated_revenue.sql        ← revenue_enriched   (EXPORT TARGET)
  curated_backlog.sql        ← backlog_enriched   (EXPORT TARGET)
  curated_gl.sql             ← gl_enriched        (EXPORT TARGET)
  revenue_by_customer.sql    ← curated_revenue    (SUMMARY)
  revenue_by_product.sql     ← curated_revenue    (SUMMARY)
  revenue_by_region.sql      ← curated_revenue    (SUMMARY)
  gl_summary.sql             ← curated_gl         (SUMMARY)
  item_group_qc.sql          ← revenue_item_group_enriched  (QC)
```

## About `src/transform.py`

`transform.py` is a **deprecated library module** — not a pipeline step.

It is kept because `run_sqlmesh.py` imports shared utilities from it:
- `TransformResult` (dataclass used everywhere)
- `build_cumulative_tables` (YTD logic)
- `_register_table`, `_register_view`, `_fetch_scalar`
- `_coalesce_sum`, `_collect_unmapped_warnings`
- `_sql_literal`, `_safe_identifier`, `_IDENTIFIER_RE`

The legacy `run_transform()` function inside it **has been removed**.  A stub exists
only to give a clear error if someone calls it directly (which no normal path does).

`run.py` has a fallback: `from src.transform import run_transform` — this is only
reached if `sqlmesh` fails to import.  In that case, `run_transform` raises `RuntimeError`
with a message directing the user to install requirements.

**Do not** add transformation logic to `transform.py`.  Use SQLMesh models instead.

---

These rules exist because downstream code depends on specific interfaces.  Breaking them will break the pipeline.

1. **`src/run.py` is the entry point.** Do not replace it.  Do not rename its commands.
2. **`run_transform(month, config)` must return a `TransformResult` object** (defined in `transform.py`).  `export.py` reads `.con`, `.table_names`, `.row_counts`, `.warnings`, `.control_totals` from it.
3. **Curated table names are fixed**: `curated_revenue`, `curated_backlog`, `curated_gl`.  `export.py` uses these exact names.
4. **All SQLMesh models must have a `MODEL (name reporting_automation.model_name, kind FULL, ...)` block.**  Models without this block are invisible to SQLMesh.
5. **Staging models read from Parquet variables, not from Excel.**  `prepare_data.py` converts Excel → Parquet first.
6. **All SQLMesh variables are passed via the `Config` object** in `run_sqlmesh.py`, never via `os.environ`.
7. **No business joins in staging models.**  `stg_*` models only read, cast, and normalise.  Joins belong in `*_enriched` models.
8. **No `read_xlsx()` in SQLMesh models.**  Excel is handled by Polars in `prepare_data.py`.
9. **Monthly folder convention is `YYYY/MM/`.**  The cumulative logic in `transform.py` reads from `data/finalized/YYYY/MM/` using this convention.
10. **Do not add Pandas to new code.**  Polars for file prep; SQL for transforms.

---

## Expected Workflow (How to Make a Change)

### To add a new source dataset

1. Add the Excel file to `prepare_data.py`:
   - Call `_prepare_one(pl, "new_dataset", source_path, prepared_dir / "new_dataset.parquet", sheet, result)`

2. Add a variable to `_build_sm_variables()` in `run_sqlmesh.py`:
   - `"PREPARED_NEW_DATASET_PATH": _prep("new_dataset.parquet")`

3. Add the default to `sqlmesh.yml` variables section:
   - `PREPARED_NEW_DATASET_PATH: "../../data/prepared/2025/01/new_dataset.parquet"`

4. Create staging model `src/sqlmesh_project/models/staging/stg_new_dataset.sql`:
   ```sql
   MODEL (
     name reporting_automation.stg_new_dataset,
     kind FULL,
     dialect duckdb,
     description 'New dataset: typed and cleaned from prepared parquet'
   );
   SELECT ... FROM read_parquet(@PREPARED_NEW_DATASET_PATH) WHERE ...
   ```

5. If needed, create intermediate model `*_enriched.sql` with JOINs.

6. If needed, create mart model `curated_new_dataset.sql`.

7. If it should be exported, add it to `_CURATED_TABLES` in `export.py`.

8. Add SQL tests in `tests/`.

---

### To fix a bug in a calculation

1. Find the model that contains the wrong logic (staging → intermediate → mart, check each in order).
2. Edit the SQL in `src/sqlmesh_project/models/.../<model>.sql`.
3. Delete `data/transform/YYYY/MM/sqlmesh.db` to force SQLMesh to re-run all models.
4. Run `python src/run.py run` to test.
5. Do NOT also fix the same calculation in `transform.py` — the legacy file is a fallback only.

---

### To add a new mapping file

1. Place the Excel file in `mappings/current/`.
2. Add it to `prepare_data.py` (call `_prepare_one(...)` in the mappings section).
3. Add the variable to `run_sqlmesh.py` and `sqlmesh.yml`.
4. Create `src/sqlmesh_project/models/staging/map_new_mapping.sql`.
5. Update intermediate models that should JOIN to it.
6. Update `src/config.py`'s `DEFAULT_SCHEMA.mappings` if validation should check this file.

---

## Files to Inspect First (Before Any Change)

| File | What it tells you |
|------|-------------------|
| `src/run.py` | Pipeline orchestration; what steps exist and their order |
| `src/run_sqlmesh.py` | How SQLMesh is invoked; what variables are passed |
| `src/prepare_data.py` | What Excel files are converted to Parquet |
| `src/sqlmesh_project/sqlmesh.yml` | SQLMesh project config and default variables |
| `src/transform.py` | Legacy implementation; reference for column schemas |
| `src/export.py` | What tables and views export.py expects to exist |
| `src/config.py` | Schema registry; expected columns for validation |
| `docs/design-decisions.md` | Architecture decisions and constraints |

---

## E2E Integration Test

`tools/run_e2e_pipeline_test.py` runs a full local smoke test of the pipeline:
- Executes every stage (promote → snapshot → validate → prepare → sqlmesh → export → report → manifest)
- Download is **skipped by default** (requires MFA / browser automation)
- Does not duplicate business logic — calls existing `src/` functions directly
- Returns exit code `0` on pass, `1` on failure

Quick usage:
```bash
python tools/run_e2e_pipeline_test.py --verbose
python tools/run_e2e_pipeline_test.py --dry-run     # no files modified
```

Full guide: `docs/e2e-integration-test.md`

Pytest integration:
```bash
RUN_E2E_PIPELINE_TEST=1 pytest tests/integration/ -m integration -v
```

---

## Coding Style

- All new Python code uses `from __future__ import annotations`.
- Module-level path bootstrap pattern for direct execution:
  ```python
  if __package__ in {None, ""}:
      sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
      from src.module import something
  else:
      from .module import something
  ```
- SQLMesh model files follow this structure:
  ```sql
  -- Description comment (multi-line)
  -- Required variable: VARIABLE_NAME

  MODEL (
    name reporting_automation.model_name,
    kind FULL,
    dialect duckdb,
    description 'One-line description'
  );

  SELECT
    col1,
    col2
  FROM reporting_automation.other_model
  WHERE ...
  ```
- Column aliases use consistent snake_case names matching the legacy `transform.py` output where applicable.
- SQL keyword case: uppercase (`SELECT`, `FROM`, `WHERE`, `LEFT JOIN`, `GROUP BY`, `ORDER BY`).
- No trailing semicolons in SELECT statements inside CTEs.

---

## How to Add Models — Checklist

Before submitting a new SQLMesh model, verify:

- [ ] File is in the correct subdirectory (`staging/`, `intermediate/`, or `marts/`)
- [ ] File has a `MODEL (name reporting_automation.xxx, kind FULL, dialect duckdb, ...)` block
- [ ] All referenced tables use `reporting_automation.table_name` prefix
- [ ] All file path references use `@VARIABLE_NAME` (not hardcoded strings)
- [ ] Staging models contain NO JOINs
- [ ] Intermediate models join staging to staging or staging to maps
- [ ] Mart models join intermediate to nothing (or to other marts for summaries)
- [ ] New variable is in `_build_sm_variables()` in `run_sqlmesh.py`
- [ ] New variable default is in `sqlmesh.yml`
- [ ] SQL test exists for the new curated output
- [ ] `prepare_data.py` converts the source file to Parquet (if it's a new Excel input)

---

## How to Avoid Inventing New Architecture

**Before writing code, ask:**

1. Does a model with this purpose already exist?
   - Look in `src/sqlmesh_project/models/` first.
   
2. Can this logic be expressed as SQL?
   - If yes, it belongs in SQLMesh, not Python.
   
3. Does this require reading an Excel file?
   - If yes, add it to `prepare_data.py`, not to a SQLMesh model.
   
4. Does this change the user's command-line experience?
   - If yes, think twice.  `run.py` commands are stable.
   
5. Does this add a dependency (new Python package)?
   - Only add packages that are truly necessary and add them to `requirements.txt`.
   
6. Will this break cumulative (YTD) calculations?
   - Check `build_cumulative_tables()` in `transform.py` to see what table names it expects.

---

## Final Checklist Before Returning Changes

- [ ] All modified SQLMesh models have proper `MODEL (...)` blocks
- [ ] `python src/run.py run` can still be invoked without errors
- [ ] No hardcoded paths, months, or column names in SQL models
- [ ] `TransformResult` structure is preserved
- [ ] New variables are in both `run_sqlmesh.py` and `sqlmesh.yml`
- [ ] `docs/pipeline.md` is updated if steps changed
- [ ] `docs/design-decisions.md` TODOs section is updated if new TODOs were created
- [ ] This brief is still accurate (update it if architecture changed)
- [ ] No Pandas used in new code
- [ ] No `read_xlsx()` in SQLMesh models
- [ ] No OS env var pollution for SQLMesh variables
