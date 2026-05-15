# Pipeline Overview

This document describes the end-to-end monthly reporting pipeline: every step, which script drives it, what inputs it expects, and what outputs it produces.

---

## Architecture at a Glance

```
QAD / manual source
        │
        ▼
  raw_temp/YYYY/MM/          ← downloaded raw Excel files
        │  (promote)
        ▼
  raw/YYYY/MM/               ← approved source-of-truth files
        │  (prepare_data)
        ▼
  prepared/YYYY/MM/          ← normalised Parquet (Polars)
        │  (SQLMesh + DuckDB)
        ▼
  transform/YYYY/MM/sqlmesh.db   ← SQLMesh-managed transform database
        │  (export)
        ▼
  curated/YYYY/MM/vN/        ← curated Parquet + CSV
        │  (validate + report)
        ▼
  output/YYYY/MM/vN/         ← Excel report + manifest JSON
        │  (finalize)
        ▼
  finalized/YYYY/MM/         ← locked YTD snapshot
```

---

## Step 1 — QAD Download

**Purpose:** Retrieve raw monthly data files from QAD (the ERP system).

**Script:** `src/download.py`  
**Entry point:** `python src/run.py download` or menu option 1

**How it works:**

- Reads `download_sources` from config (`config/pipeline.yaml` or `config/settings.xlsx`)
- For each enabled source, selects the appropriate downloader:
  - `QADReportDownloader` — uses Playwright browser automation to log into the QAD web UI, run the report, and download the result
  - `ManualDownloader` — no-op; just checks that the file is already present
  - `SFTPDownloader` — stub only; not yet implemented
- Downloaded files land in `data/raw_temp/YYYY/MM/`
- A `download_log.json` is written recording filenames and timestamps

**Current QAD report sources (as of pipeline.yaml):**

| Key | Domain | Report type |
|-----|--------|-------------|
| `revenue_hsiousa` | HSIOUSA | Revenue |
| `revenue_hsiocan` | HSIOCAN | Revenue |
| `revenue_hsiochn` | HSIOCHN | Revenue |
| `revenue_hsiocfc` | HSIOCFC | Revenue |
| `backlog_hsiousa` | HSIOUSA | Backlog |
| `backlog_hsiocan` | HSIOCAN | Backlog |
| `itemcost_hsiochn` | HSIOCHN | Item cost |
| `itemcost_hsiocfc` | HSIOCFC | Item cost |
| `itemcost_hsioin` | HSIOIN | Item cost |
| `itemcost_hsiovtnm` | HSIOVTNM | Item cost |

**Config keys:** `download_sources.qad_reports[*].enabled`, `report_url_key`, `filters`

---

## Step 2 — Raw File Storage and Promotion

**Purpose:** Move reviewed files from the staging area (`raw_temp`) to the approved source-of-truth (`raw`).

**Script:** `src/promote.py`  
**Entry point:** `python src/run.py promote` or menu option 2

**How it works:**

- Reads each file from `data/raw_temp/YYYY/MM/`
- Computes a SHA-256 hash for integrity
- Copies the file to `data/raw/YYYY/MM/`
- Writes `data/raw/YYYY/MM/promote_log.json` recording filename, hash, and promotion timestamp

**Why this step exists:** It creates a clean handoff point. You can inspect files in `raw_temp` before committing them as the month's source of truth.

---

## Step 3 — Mapping Snapshot

**Purpose:** Freeze a copy of the current mapping files so every run is reproducible.

**Script:** `src/snapshot.py`  
**Called by:** `run.py` as part of the pipeline runner, or standalone via menu option 6

**How it works:**

- Copies `mappings/current/*.xlsx` → `mappings/snapshots/YYYY/MM/`
- Raises `SnapshotExistsError` if a snapshot already exists (prevents accidental overwrite)

---

## Step 4 — Validation

**Purpose:** Verify that raw files match the expected schema, row counts, and mapping coverage before any transformation runs.

**Script:** `src/validate.py`  
**Entry point:** `python src/run.py validate` or run as part of `python src/run.py run`

**Checks performed:**

| Check | Detail |
|-------|--------|
| File presence | Raw files exist in `data/raw/YYYY/MM/` |
| Column existence | All expected columns present (from `DEFAULT_SCHEMA` in `src/config.py`) |
| Null fields | Critical columns have no nulls |
| Row count threshold | Row count ≥ configured minimum |
| Value checks | Non-negative amounts |
| Date range | Invoice / order dates within the report month |
| Mapping file presence | `mappings/current/*.xlsx` all present |
| Mapping coverage | No unmapped customer / item / account codes |

**Config keys:** `thresholds.minimum_revenue_rows`, `minimum_backlog_rows`, `minimum_gl_rows`

---

## Step 5 — Data Preparation (Raw → Parquet)

**Purpose:** Normalise raw Excel/Parquet files into clean, consistently-typed Parquet files that SQLMesh models can read.

**Script:** `src/prepare_data.py`  
**Called by:** `src/run_sqlmesh.py` automatically before SQLMesh runs

**How it works:**

- Reads enabled raw files from `data/raw/YYYY/MM/`
- Uses Polars for fast, memory-efficient conversion
- Sanitises column names (lowercase, underscores)
- Casts data types
- Writes one Parquet file per dataset to `data/prepared/YYYY/MM/`:
  - `revenue.parquet`, `backlog.parquet`, `gl_transactions.parquet`, `item_cost.parquet`
  - Per-domain files: `hsiousa_revenue.parquet`, `hsiocan_revenue.parquet`, etc.
  - Mapping files: `customer_mapping.parquet`, `item_mapping.parquet`, `account_mapping.parquet`, `site_mapping.parquet`
  - Lookup derivations: `item_cost_lookup.parquet`, `customer_oem_lookup.parquet`, `billto_customer_lookup.parquet`, `country_lookup.parquet`, `wh_reporting_lookup.parquet`

---

## Step 6 — SQLMesh Transformation

**Purpose:** Run all SQL models to produce the curated reporting tables.

**Script:** `src/run_sqlmesh.py`  
**Called by:** `run.py` as `run_transform()`  
**Entry point:** `python src/run.py run` or menu option 3

**How it works:**

1. Calls `prepare_data.prepare()` to produce Parquet files (Step 5)
2. Builds a SQLMesh `Config` object with the month-specific DuckDB path and runtime variables:
   - `report_month`: YYYY-MM
   - `fx_rate`: from config (default 1.35)
   - `EXCEL_DATA_SHEET`: sheet name in source Excel files
   - `PREPARED_DATA_DIR`: absolute path to `data/prepared/YYYY/MM/`
3. Runs `ctx.plan(auto_apply=True, environment="prod")` — materialises all models into the DuckDB file
4. Connects to the DuckDB file and creates compatibility views (`curated_revenue`, `mart_sqldb`) in the default schema so `export.py` can access tables by plain name

**SQLMesh project location:** `src/sqlmesh_project/`

**SQLMesh models:**

| Model | Layer | Purpose |
|-------|-------|---------|
| `stg_revenue.sql` | Staging | Consolidated revenue from all domains |
| `stg_hsiousa_revenue.sql` | Staging | HSIOUSA domain revenue |
| `stg_hsiocan_revenue.sql` | Staging | HSIOCAN domain revenue |
| `stg_hsiochn_revenue.sql` | Staging | HSIOCHN domain revenue |
| `stg_hsiocfc_revenue.sql` | Staging | HSIOCFC domain revenue |
| `stg_revenue_qad_all_domains.sql` | Staging | All-domain QAD revenue union |
| `stg_item_cost.sql` | Staging | Item cost per domain+site+item |
| `map_item_group.sql` | Staging | PC → item group mapping |
| `map_item_cost.sql` | Staging | Legacy manual item cost lookup |
| `map_customer_oem.sql` | Staging | Bill-to → OEM reporting customer |
| `map_billto_customer.sql` | Staging | Bill-to → customer display name |
| `map_country_reporting.sql` | Staging | Country code → reporting country |
| `map_warehouse_reporting.sql` | Staging | Warehouse/site → reporting WH |
| `map_cost_multiplier.sql` | Staging | Cost-set multiplier by WH |
| `map_item_cost_fx_rates.sql` | Staging | Item cost FX rate by domain |
| `mart_sqldb.sql` | Mart | Central business mart; joins revenue + all lookups; 63 columns |
| `curated_revenue.sql` | Mart | Final curated export table (selects from `mart_sqldb`) |

**Transform database path:** `data/transform/YYYY/MM/sqlmesh.db`

**Schema:** SQLMesh materialises tables into the `reporting_automation` schema inside the DuckDB file.

---

## Step 7 — Export

**Purpose:** Write curated tables from the DuckDB file to Parquet and CSV so downstream steps and humans can access the data.

**Script:** `src/export.py`  
**Called by:** `run.py` pipeline runner

**Outputs:**

- `data/curated/YYYY/MM/vN/*.parquet` — curated Parquet files
- `data/curated/YYYY/MM/vN/*.csv` — curated CSV files
- `data/curated_readable/YYYY/MM/vN/summaries/*.csv` — human-readable summaries
- `data/curated_readable/YYYY/MM/vN/ytd_summaries/*.csv` — YTD summaries

---

## Step 8 — Excel Report Generation

**Purpose:** Populate the Excel report template with the curated data.

**Script:** `src/report.py`  
**Called by:** `run.py` pipeline runner

**How it works:**

- Reads template from `templates/v1/`
- Replaces placeholders: `[REPORT_MONTH]`, `[GENERATED_AT]`, `[RUN_VERSION]`
- Populates sheets from curated CSV files
- Applies formatting: currency columns, percentage columns, date columns, alternating row fills
- Writes output to `output/YYYY/MM/vN/financial_report_YYYY_MM_vN.xlsx`

---

## Step 9 — Manifest

**Purpose:** Write a complete audit trail for the run.

**Script:** `src/manifest.py`  
**Called by:** `run.py` pipeline runner at the end of every run

**Output:** `output/YYYY/MM/vN/report_meta.json`

**Contents:** input filenames and hashes, row counts, control totals (revenue sum, backlog sum, GL debits/credits), warnings, run version, timestamp.

---

## Step 10 — Finalize (Manual)

**Purpose:** Lock the month's curated output as the permanent YTD source.

**Script:** `src/finalize.py`  
**Entry point:** `python src/run.py finalize` or menu option 4

**How it works:**

- Copies `data/curated/YYYY/MM/vN/` → `data/finalized/YYYY/MM/`
- Once finalized, this month contributes to future YTD calculations

---

## Configuration Files

| File | Purpose |
|------|---------|
| `config/pipeline.yaml` | Active runtime config (month, version, paths, FX rates, download sources) |
| `config/settings.xlsx` | Legacy Excel config (auto-detected as fallback) |
| `src/config.py` | Config system: `PipelineConfig` dataclass, `DEFAULT_SCHEMA` column registry, path derivation |
| `src/sqlmesh_project/sqlmesh.yml` | SQLMesh project config; database path overridden at runtime |

**Month format:** `YYYY-MM` (e.g., `2026-04` for April 2026).  
**Version:** auto-increments (`v1`, `v2`, `v3`) unless specified manually.

---

## Entry Points Summary

| Command | What it runs |
|---------|-------------|
| `python src/run.py menu` | Interactive menu (default) |
| `python src/run.py download` | Step 1: download QAD files |
| `python src/run.py promote` | Step 2: promote raw_temp → raw |
| `python src/run.py validate` | Step 4: validate raw files only |
| `python src/run.py run` | Steps 3–9: snapshot → validate → transform → export → report → manifest |
| `python src/run.py finalize` | Step 10: lock finalized snapshot |
| `python src/run.py snapshot` | Snapshot mappings only |
| `python src/run.py status` | Show run history |
| `python src/run.py rerun` | Re-run with auto-incremented version |
| `python src/run.py anonymize` | Anonymise raw data for sharing |
| `launch.bat` | Windows launcher (activates venv, opens menu) |

---

## Key Assumptions

- QAD is the source for revenue, backlog, and item-cost data. GL data is sourced manually or separately.
- All domains (HSIOUSA, HSIOCAN, HSIOCHN, HSIOCFC, HSIOIN, HSIOVTNM) report in their local currency; the FX rate in config converts to the reporting currency.
- Mapping files (`mappings/current/*.xlsx`) must be maintained by the analyst before each run.
- The Excel report template (`templates/v1/`) must exist before `run_report` is called.
- `src/transform.py` is the legacy DuckDB transform path; `src/run_sqlmesh.py` is the current path. `run.py` prefers SQLMesh and falls back to `transform.py` only if SQLMesh is not installed.
