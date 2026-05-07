# Pipeline Documentation

---

## Section A — What This Pipeline Does (Non-Technical)

### What is this system?

This system automates the monthly financial reporting process.  Every month it takes raw data files from the company's ERP system, applies mapping tables that tell it how to classify customers, products, and accounts, runs a series of calculations, and produces a final Excel report plus a set of clean data files.

Think of it as an automated spreadsheet assistant: it does in seconds the same work that a human analyst would do manually in hours, and it keeps an exact record of every step.

---

### Where do files go?

The system uses a predictable folder structure based on the reporting month (YYYY = year, MM = month number, e.g. 2026/05 for May 2026):

| Folder | What goes there |
|--------|----------------|
| `data/raw_temp/YYYY/MM/` | Files you download or receive from QAD; waiting to be reviewed |
| `data/raw/YYYY/MM/` | Approved raw files; moved here by the **Promote** step |
| `mappings/current/` | The master mapping files (customer list, account list, etc.) |
| `mappings/snapshots/YYYY/MM/` | A frozen copy of the mappings used for this month's run |
| `data/prepared/YYYY/MM/` | Normalised versions of all source files, ready for calculations |
| `data/transform/YYYY/MM/` | Internal calculation database (SQLMesh/DuckDB) |
| `data/curated/YYYY/MM/vN/` | Final calculated data files (Parquet + CSV) |
| `data/curated_readable/YYYY/MM/vN/` | Human-readable CSV summaries |
| `output/YYYY/MM/vN/` | The Excel report and a JSON metadata file |
| `data/finalized/YYYY/MM/` | Locked monthly snapshot used for year-to-date (YTD) calculations |

The `vN` in the folder names means "version N".  If you run the pipeline twice in the same month, the second run creates `v2`, the third creates `v3`, and so on.

---

### What does each step mean?

**Download**
Retrieve the source data files from QAD (the ERP system).  This can happen automatically (the system logs into the QAD web interface and downloads the files) or manually (you copy the files yourself).  Files land in `data/raw_temp/YYYY/MM/`.

**Promote**
Review the files in `raw_temp` and copy them into the official `data/raw/YYYY/MM/` folder.  This step records exactly which files were used (file name, size, and a fingerprint called SHA256) so you can always trace back where the data came from.

**Snapshot**
Take a frozen copy of the mapping files from `mappings/current/` and save them in `mappings/snapshots/YYYY/MM/`.  This is important: if you later update the mapping files, the old snapshot ensures last month's report can always be reproduced exactly.

**Validate**
Check that the source files are complete and correct before doing any calculations:
- Are all required files present?
- Do the files have the expected columns?
- Are the row counts above the minimum thresholds?
- Are there any missing values in critical fields?
- Are the dates within the expected month?
- Are the mapping files present and properly formatted?

If validation fails, the pipeline stops and shows you exactly what is wrong.

**Transform**
Apply all the business calculations:
1. Read the raw data and clean it up (remove blanks, fix data types).
2. Join the data to the mapping tables to add customer names, product categories, account classifications, etc.
3. Flag any rows that could not be mapped.
4. Apply currency conversion where needed.
5. Filter to the current reporting month.
6. Build summary totals by customer, product, and region.

**Export**
Write the final calculated data to files:
- Parquet files in `data/curated/` (efficient format for further analysis)
- CSV files in `data/curated_readable/` (easy to open in Excel)
- Summary CSV files in the `summaries/` and `ytd_summaries/` sub-folders

**Report**
Fill in the Excel report template with the exported data.  The report is saved in `output/YYYY/MM/vN/`.

**Manifest**
Write a JSON file (`report_meta.json`) that records every detail of the run: which files were used, how many rows were in each dataset, what warnings occurred, how long the run took, and where all output files are located.

**Finalize** (manual step, after validating the report)
Once you are happy with the report, run the Finalize step.  This copies the curated data to `data/finalized/YYYY/MM/` and locks the files so they cannot be accidentally changed.  Finalized months are used to build year-to-date (YTD) cumulative totals in future months.

---

### What do you need to do each month?

1. **Copy files** from QAD into `data/raw_temp/YYYY/MM/`
   (or use the Download option to do it automatically)

2. **Update the Report Month** in `config/settings.xlsx` → Run Settings sheet

3. **Start the launcher** (`launch.bat` on Windows, `launch.sh` on Mac/Linux)

4. **Choose Option 1** — Promote files from raw_temp to raw

5. **Choose Option 2** — Run the full pipeline (validate, transform, export, report, manifest)

6. **Review the Excel report** in `output/YYYY/MM/v1/`

7. If you need to fix something, update the source files and rerun — the system will create `v2`

8. When satisfied, **run Finalize** (Option 3 or `python src/run.py finalize`)

---

### What outputs are produced?

| Output | Location | What it contains |
|--------|----------|-----------------|
| `curated_revenue.parquet` | `data/curated/YYYY/MM/vN/` | Full revenue detail for the month |
| `curated_backlog.parquet` | `data/curated/YYYY/MM/vN/` | Full order backlog snapshot |
| `curated_gl.parquet` | `data/curated/YYYY/MM/vN/` | Full GL transaction detail |
| `revenue_by_customer.csv` | `data/curated_readable/.../summaries/` | Revenue totals per customer |
| `revenue_by_product.csv` | `data/curated_readable/.../summaries/` | Revenue totals per product |
| `revenue_by_region.csv` | `data/curated_readable/.../summaries/` | Revenue totals per region |
| `gl_summary.csv` | `data/curated_readable/.../summaries/` | GL totals per account category |
| `financial_report_YYYY_MM_vN.xlsx` | `output/YYYY/MM/vN/` | The Excel report |
| `report_meta.json` | `output/YYYY/MM/vN/` | Full run audit trail |

---

### What to check if something fails

**"Required file missing"**
A source file was not found in `data/raw/YYYY/MM/`.  Check that you ran the Promote step, and that the file names match what is configured in `config/settings.xlsx`.

**"Column mismatch"**
The source file has different columns than expected.  The QAD export format may have changed.  Compare the file's actual columns against the expected columns shown in the error message.

**"Row count below minimum"**
Fewer rows than expected.  Check whether the QAD export covers the full month and was not accidentally filtered.

**"UNMAPPED rows"**
Some customer codes, item codes, or account codes are not in the mapping files.  Open the mapping files in `mappings/current/` and add the missing codes.  Then re-run Snapshot + pipeline.

**"SQLMesh plan failed"**
The calculation engine encountered a problem.  Check the log file in `logs/YYYY/MM/` for detail.  If a specific model name is mentioned (e.g. `curated_revenue`), look at that SQL file in `src/sqlmesh_project/models/`.

**"Version already exists"**
Version v1 already exists for this month and has data in it.  Set `Run Version` to `auto` in `config/settings.xlsx` to automatically create v2.

---

## Section B — Technical Design

### Architecture overview

```
Raw Excel files (QAD)
        │
        ▼  Polars (prepare_data.py)
Normalised Parquet files   ──────────────────────────────────────────┐
        │                                                             │
        ▼  SQLMesh / DuckDB (src/sqlmesh_project/)                   │
┌───────────────────────────────────────────────────────────────────────┐
│                                                                       │
│  Layer 1: Staging   (stg_revenue, stg_backlog, stg_gl, map_*)        │
│       ↓                                                               │
│  Layer 2: Intermediate  (revenue_enriched, backlog_enriched, ...)     │
│       ↓                                                               │
│  Layer 3: Mart  (curated_revenue, curated_backlog, curated_gl,        │
│                  revenue_by_customer, revenue_by_product, ...)         │
│                                                                       │
│  DuckDB state file: data/transform/YYYY/MM/sqlmesh.db                │
└───────────────────────────────────────────────────────────────────────┘
        │
        ▼  export.py
Parquet + CSV files  →  data/curated/  and  data/curated_readable/
        │
        ▼  report.py
Excel report  →  output/YYYY/MM/vN/financial_report_YYYY_MM_vN.xlsx
        │
        ▼  manifest.py
Audit file   →  output/YYYY/MM/vN/report_meta.json
```

---

### Folder structure

```
reporting-automation/
├── config/
│   ├── settings.xlsx               Main configuration (business users edit this)
│   ├── pipeline.yaml               Auto-generated YAML mirror of settings.xlsx
│   └── settings.yaml.example       Reference template
├── data/
│   ├── raw_temp/YYYY/MM/           Downloaded files awaiting promotion
│   ├── raw/YYYY/MM/                Promoted raw files (source of truth)
│   ├── prepared/YYYY/MM/           Polars-normalised Parquet (Polars output)
│   ├── transform/YYYY/MM/          SQLMesh/DuckDB state file
│   ├── curated/YYYY/MM/vN/         Final Parquet + CSV exports
│   ├── curated_readable/YYYY/MM/vN/ Human-readable CSV summaries
│   └── finalized/YYYY/MM/          Locked snapshots for YTD aggregation
├── mappings/
│   ├── current/                    Live mapping files (edit these)
│   └── snapshots/YYYY/MM/          Frozen copies per month
├── output/YYYY/MM/vN/              Excel report + report_meta.json
├── src/
│   ├── run.py                      Main CLI entry point
│   ├── run_sqlmesh.py              SQLMesh adapter (transform step)
│   ├── prepare_data.py             Polars preparation (Excel → Parquet)
│   ├── transform.py                Legacy DuckDB transform (fallback)
│   ├── export.py                   Export to Parquet/CSV
│   ├── report.py                   Excel report population
│   ├── validate.py                 Pre-transform validation
│   ├── snapshot.py                 Mapping snapshot
│   ├── promote.py                  raw_temp → raw promotion
│   ├── finalize.py                 Lock finalized months
│   ├── manifest.py                 Write report_meta.json
│   ├── config.py / config_loader.py  Configuration loading
│   └── sqlmesh_project/
│       ├── sqlmesh.yml             SQLMesh project config
│       ├── models/
│       │   ├── staging/            stg_* and map_* models
│       │   ├── intermediate/       *_enriched models
│       │   └── marts/              curated_*, *_by_*, gl_summary
│       └── tests/                  SQL quality tests
├── docs/
│   ├── pipeline.md                 This file
│   ├── design-decisions.md        Architecture decisions for developers
│   └── llm-agent-brief.md         Guide for AI coding agents
└── templates/v1/                   Excel report template
```

---

### SQLMesh model layers

#### Layer 1: Staging

**Purpose**: Read prepared Parquet files and apply minimal type casting and null normalisation.  No business logic.

| Model | Reads from | Outputs |
|-------|-----------|---------|
| `stg_revenue` | `PREPARED_REVENUE_PATH` | Typed, cleaned revenue rows |
| `stg_backlog` | `PREPARED_BACKLOG_PATH` | Typed, cleaned backlog rows |
| `stg_gl` | `PREPARED_GL_PATH` | Typed, cleaned GL rows |
| `stg_hsiocfc_revenue` | `HSIOCFC_REVENUE_PATH` | HSIOCFC revenue (optional) |
| `stg_hsiochn_revenue` | `HSIOCHN_REVENUE_PATH` | HSIOCHN revenue (optional) |
| `map_customer` | `PREPARED_CUSTOMER_MAPPING_PATH` | Customer code → name/region/segment |
| `map_account` | `PREPARED_ACCOUNT_MAPPING_PATH` | Account code → name/category |
| `map_item` | `PREPARED_ITEM_MAPPING_PATH` | Item code → name/family/line |
| `map_site` | `PREPARED_SITE_MAPPING_PATH` | Site code → name/region/country/currency |
| `map_item_group` | `PREPARED_ITEM_GROUP_MAPPING_PATH` | PC → PG/item group (optional) |

#### Layer 2: Intermediate

**Purpose**: Join staging tables to mapping tables.  Add enriched attributes and mapping status flags.

| Model | Joins | Outputs |
|-------|-------|---------|
| `revenue_enriched` | `stg_revenue` + `map_customer` + `map_item` + `map_site` | Revenue with full customer/product/site attributes |
| `backlog_enriched` | `stg_backlog` + `map_customer` + `map_item` + `map_site` | Backlog with full attributes |
| `gl_enriched` | `stg_gl` + `map_account` | GL with account name and category |
| `revenue_item_group_enriched` | `stg_hsiocfc_revenue` + `stg_hsiochn_revenue` + `map_item_group` | HSIOCFC+HSIOCHN revenue with item group mapping |

#### Layer 3: Marts

**Purpose**: Final business-ready outputs for export and reporting.

| Model | Source | Outputs |
|-------|--------|---------|
| `curated_revenue` | `revenue_enriched` | Full monthly revenue detail |
| `curated_backlog` | `backlog_enriched` | Full monthly backlog |
| `curated_gl` | `gl_enriched` | Full monthly GL transactions |
| `revenue_by_customer` | `curated_revenue` | Revenue grouped by customer |
| `revenue_by_product` | `curated_revenue` | Revenue grouped by product |
| `revenue_by_region` | `curated_revenue` | Revenue grouped by region |
| `gl_summary` | `curated_gl` | GL grouped by account category |
| `item_group_qc` | `revenue_item_group_enriched` | Item group mapping quality check |

---

### Polars role

Polars is used **only** in the preparation step (`src/prepare_data.py`).

What it does:
- Read raw Excel files (robust to encoding issues, merged cells)
- Normalise column names to lowercase snake_case
- Trim leading/trailing whitespace from all string columns
- Write deterministic Parquet output to `data/prepared/YYYY/MM/`

What it does NOT do:
- Business joins or enrichment (that is SQLMesh's job)
- Any type coercion that belongs in the staging SQL layer

---

### DuckDB role

DuckDB is the analytical engine for SQLMesh.  A month-specific database file is created at:

```
data/transform/YYYY/MM/sqlmesh.db
```

After the SQLMesh plan runs, this file contains all materialised model tables in the `reporting_automation` schema (e.g. `reporting_automation.curated_revenue`).

`run_sqlmesh.py` then connects to this file and creates plain-name views (`curated_revenue`, etc.) for compatibility with `export.py`.

---

### Environment variables and config

All pipeline parameters come from `config/settings.xlsx` (or `config/pipeline.yaml`).  SQLMesh variables are injected programmatically via the `Config` object in `run_sqlmesh.py` — they are never set as OS environment variables.

Key variables passed to SQLMesh at runtime:

| Variable | Source |
|----------|--------|
| `report_month` | `config["month"]` |
| `fx_rate` | `config["transform"]["fx_rate"]` |
| `PREPARED_REVENUE_PATH` | `data/prepared/YYYY/MM/revenue.parquet` |
| `PREPARED_BACKLOG_PATH` | `data/prepared/YYYY/MM/backlog.parquet` |
| `PREPARED_GL_PATH` | `data/prepared/YYYY/MM/gl_transactions.parquet` |
| `PREPARED_*_MAPPING_PATH` | `data/prepared/YYYY/MM/<mapping>.parquet` |

---

### How dependencies work

SQLMesh automatically resolves model dependencies by parsing the SQL `FROM` clauses.  When model A references `reporting_automation.stg_revenue`, SQLMesh knows it must run `stg_revenue` before model A.

The dependency order for a typical run:
```
prepare_data.py  →  stg_* / map_*  →  *_enriched  →  curated_*  →  *_by_* / summaries
```

---

### How to add a new dataset

1. Add a new staging model: `src/sqlmesh_project/models/staging/stg_new_dataset.sql`
   - Add a `MODEL (name reporting_automation.stg_new_dataset, kind FULL, ...)` block
   - Read from `@PREPARED_NEW_DATASET_PATH`
   - Cast types and normalise nulls only

2. Add the new file to `prepare_data.py` so it converts the Excel to parquet

3. Add the variable to `_build_sm_variables()` in `run_sqlmesh.py`

4. Add the default variable to `sqlmesh.yml` (for CLI usage)

5. Optionally add an intermediate model for business enrichment

6. Optionally add a mart model for the final output

7. If needed, add the table name to `export.py`'s `_CURATED_TABLES` list

---

### How to add a new mapping file

1. Place the mapping file in `mappings/current/`

2. Add a staging model: `src/sqlmesh_project/models/staging/map_new_mapping.sql`

3. Add the prepare step in `prepare_data.py`

4. Add the variable to `_build_sm_variables()` in `run_sqlmesh.py`

5. Update intermediate models that should JOIN to the new mapping

6. Update the schema registry in `src/config.py` if validation should check this file

---

### How to run the pipeline

```bash
# Full monthly pipeline
python src/run.py run

# Individual steps
python src/run.py promote
python src/prepare_data.py --month 2026-05    # (optional standalone test)
python src/run.py run

# Finalize after validation
python src/run.py finalize
```

---

### How to troubleshoot

**Check the log file**
Logs are written to `logs/YYYY/MM/`.

**Check the SQLMesh database**
```bash
# Inspect what tables SQLMesh materialised
python -c "
import duckdb
con = duckdb.connect('data/transform/2026/05/sqlmesh.db')
print(con.execute('SHOW ALL TABLES').fetchdf())
"
```

**Re-run SQLMesh only (skip prepare)**
Delete `data/transform/YYYY/MM/sqlmesh.db` to force a clean re-run of all models.

**Force re-prepare (recreate Parquet)**
Delete `data/prepared/YYYY/MM/` to force Polars to re-read the Excel files.

**Check model SQL**
All model SQL is in `src/sqlmesh_project/models/`.  Each model is a standalone SQL file that you can read and run independently in DuckDB.
