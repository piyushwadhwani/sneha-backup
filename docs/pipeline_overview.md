# Pipeline Overview

This document describes the end-to-end monthly reporting pipeline: every step, which script drives it, what inputs it expects, and what outputs it produces.

---

## Target Architecture

```
QAD / manual source
        │
        ▼
  raw_temp/YYYY/MM/              ← downloaded raw Excel files
        │  (promote)
        ▼
  raw/YYYY/MM/                   ← approved source-of-truth files
        │  (prepare_data)
        ▼
  prepared/YYYY/MM/              ← normalised Parquet (Polars)
        │
        ├──────────────────────────────────────────┐
        │  (optional dev path)                     │
        ▼                                          ▼
  data/dev/reporting_dev.duckdb      data/transform/YYYY/MM/sqlmesh.db
  (manual SQL sandbox / DBeaver)     (SQLMesh-managed production DB)
        │                                          │
        │  (iterate SQL → SQLMesh models)          │
        └──────────────────────────────────────────┘
                                                   │  (export)
                                                   ▼
                                     curated/YYYY/MM/vN/    ← Parquet + CSV
                                                   │  (validate + report)
                                                   ▼
                                     output/YYYY/MM/vN/     ← Excel report + manifest
                                                   │  (finalize)
                                                   ▼
                                     finalized/YYYY/MM/     ← locked YTD snapshot
```

See [database_development_workflow.md](database_development_workflow.md) for detail on the dev vs. production database separation.

---

## Configuration Files

| File | Purpose |
|------|---------|
| `config/settings.xlsx` | Primary config workbook; edit the **Run Settings** sheet to set month, FX rate, template version, run version |
| `config/settings.yaml` | Developer-friendly YAML alternative; auto-detected when present, takes priority over `.xlsx` |
| `config/pipeline.yaml` | Auto-generated mirror of the resolved config; written by `config_loader.py` on every load |
| `src/config.py` | Config system: `PipelineConfig` dataclass, `DEFAULT_SCHEMA` column registry, path derivation logic |
| `src/sqlmesh_project/config.yaml` | SQLMesh project config; database path and variables are overridden at runtime by `run_sqlmesh.py` |

**Month format:** `YYYY-MM` (e.g. `2026-05` for May 2026).  
**Version:** auto-increments (`v1`, `v2`, …) unless set explicitly in config.

---

## Step 1 — QAD Download

**Purpose:** Retrieve raw monthly data files from QAD (the ERP system).

**Script:** `src/download.py`  
**Entry point:** `python src/run.py download` or menu option 1

**How it works:**

- Reads `download_sources` from config
- For each enabled source, selects the appropriate downloader:
  - `QADReportDownloader` — Playwright browser automation: logs into the QAD web UI, runs the report, downloads the result
  - `ManualDownloader` — no-op; assumes the file is already present in `raw_temp`
  - `SFTPDownloader` — stub; not yet implemented
- Downloaded files land in `data/raw_temp/YYYY/MM/`
- A `download_log.json` is written recording filenames and timestamps

**QAD report sources:**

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

**Key assumptions:**
- QAD credentials come from environment variables, not from config files.
- GL data is obtained manually or via a separate source; it is not auto-downloaded.
- The Playwright browser profile is stored in `.runtime/` and persists across runs so re-login is usually not required.

---

## Step 2 — Raw File Promotion

**Purpose:** Move reviewed files from the staging area (`raw_temp`) to the approved source-of-truth (`raw`).

**Script:** `src/promote.py`  
**Entry point:** `python src/run.py promote` or menu option 2

**How it works:**

- Reads each file from `data/raw_temp/YYYY/MM/`
- Computes a SHA-256 hash for integrity
- Copies the file to `data/raw/YYYY/MM/`
- Writes `data/raw/YYYY/MM/promote_log.json` recording filename, hash, and promotion timestamp

**Why this step exists:** It creates an explicit handoff point. You can inspect files in `raw_temp` before committing them as the month's source of truth.

---

## Step 3 — Mapping Snapshot

**Purpose:** Freeze a copy of the current mapping files so every run is reproducible.

**Script:** `src/snapshot.py`  
**Called by:** `run.py` automatically at the start of `run`, or standalone via menu option 6

**How it works:**

- Copies `mappings/current/*.xlsx` → `mappings/snapshots/YYYY/MM/`
- Records SHA-256 hashes and row counts in `snapshot_meta.json`
- Raises `SnapshotExistsError` if a snapshot already exists (prevents accidental overwrite)

---

## Step 4 — Validation

**Purpose:** Verify that raw files match the expected schema, row counts, and mapping coverage before any transformation runs.

**Script:** `src/validate.py`  
**Entry point:** `python src/run.py validate` or included in `python src/run.py run`

**Checks performed:**

| Check | Detail |
|-------|--------|
| File presence | Raw files exist in `data/raw/YYYY/MM/` |
| Column existence | All expected columns present (defined in `DEFAULT_SCHEMA` in `src/config.py`) |
| Null fields | Critical columns have no nulls |
| Row count threshold | Row count ≥ configured minimum (`thresholds.*_minimum_rows` in config) |
| Value checks | Non-negative amounts |
| Date range | Invoice/order dates within the report month |
| Mapping file presence | `mappings/current/*.xlsx` all present |
| Mapping coverage | No unmapped customer/item/account codes |

Errors halt the pipeline. Warnings are logged and included in the manifest.

---

## Step 5 — Data Preparation (Raw → Parquet)

**Purpose:** Normalise raw Excel files into clean, consistently-typed Parquet files that SQLMesh staging models can read.

**Script:** `src/prepare_data.py`  
**Called by:** `src/run_sqlmesh.py` automatically before SQLMesh runs

**How it works:**

- Reads enabled raw files from `data/raw/YYYY/MM/` and mapping files from `mappings/snapshots/YYYY/MM/`
- Uses Polars for fast, memory-efficient conversion
- Sanitises column names (lowercase, underscores, no special characters)
- Writes one Parquet file per dataset to `data/prepared/YYYY/MM/`:
  - `revenue.parquet`, `backlog.parquet`, `gl_transactions.parquet`, `item_cost.parquet`
  - Per-domain files: `hsiousa_revenue.parquet`, `hsiocan_revenue.parquet`, `hsiochn_revenue.parquet`, `hsiocfc_revenue.parquet`
  - Mapping files: `customer_mapping.parquet`, `item_mapping.parquet`, `account_mapping.parquet`, `site_mapping.parquet`
  - Lookup derivations: `item_cost_lookup.parquet`, `customer_oem_lookup.parquet`, `billto_customer_lookup.parquet`, `country_lookup.parquet`, `wh_reporting_lookup.parquet`

Polars is used **only** in this preparation step. All business joins and enrichments happen in SQLMesh SQL.

---

## Step 6 — SQLMesh Transformation

**Purpose:** Run all SQL models to produce the curated reporting tables.

**Script:** `src/run_sqlmesh.py`  
**Called by:** `run.py` as `run_transform()`  
**Entry point:** `python src/run.py run` or menu option 3

**How it works:**

1. Calls `prepare_data.prepare()` to produce Parquet files (Step 5)
2. Builds a SQLMesh `Config` with the month-specific DuckDB path and runtime variables:
   - `report_month`: YYYY-MM
   - `fx_rate`: from config (default 1.35)
   - `EXCEL_DATA_SHEET`: sheet name in source Excel files
   - `PREPARED_DATA_DIR`: absolute path to `data/prepared/YYYY/MM/`
3. Runs `ctx.plan(auto_apply=True, environment="prod")` — materialises all models into the DuckDB file
4. Connects to DuckDB and creates compatibility views (`curated_revenue`, `mart_sqldb`) in the default schema so `export.py` can access tables by plain name
5. Builds cumulative (YTD) tables from finalized prior months

**SQLMesh project location:** `src/sqlmesh_project/`

**SQLMesh models:**

| Model | Layer | Purpose |
|-------|-------|---------|
| `stg_hsiousa_revenue.sql` | Staging | HSIOUSA domain revenue from prepared Parquet |
| `stg_hsiocan_revenue.sql` | Staging | HSIOCAN domain revenue |
| `stg_hsiochn_revenue.sql` | Staging | HSIOCHN domain revenue |
| `stg_hsiocfc_revenue.sql` | Staging | HSIOCFC domain revenue |
| `stg_revenue_qad_all_domains.sql` | Staging | Union of all four domain staging tables |
| `stg_revenue.sql` | Staging | Consolidated revenue with item group mapping applied |
| `stg_item_cost.sql` | Staging | Item cost per domain + site + item |
| `map_item_group.sql` | Staging | PC → item group mapping lookup |
| `map_item_cost.sql` | Staging | Legacy manual item cost lookup |
| `map_customer_oem.sql` | Staging | Bill-to → OEM reporting customer |
| `map_billto_customer.sql` | Staging | Bill-to → customer display name |
| `map_country_reporting.sql` | Staging | Country code → reporting country |
| `map_warehouse_reporting.sql` | Staging | Warehouse/site → reporting WH |
| `map_cost_multiplier.sql` | Staging | Cost-set multiplier by warehouse |
| `map_item_cost_fx_rates.sql` | Staging | Item cost FX rate by domain |
| `mart_sqldb.sql` | Mart | Central business mart: joins revenue + all lookups; 63 business columns + audit columns |
| `curated_revenue.sql` | Mart | Final curated export surface (selects from `mart_sqldb`) |

**Transform database path:** `data/transform/YYYY/MM/sqlmesh.db`  
**SQLMesh schema:** Tables are materialised into the `reporting_automation` schema inside the DuckDB file.

**Fallback:** `run.py` prefers SQLMesh. If SQLMesh is not installed it falls back to the legacy `src/transform.py`. The legacy path is deprecated; all new SQL work goes in SQLMesh models.

---

## Step 7 — Export (Curated Output)

**Purpose:** Write curated tables from the DuckDB file to Parquet and CSV for downstream use and human inspection.

**Script:** `src/export.py`  
**Called by:** `run.py` pipeline runner

**Outputs:**

| File | Location |
|------|----------|
| `curated_revenue.parquet` | `data/curated/YYYY/MM/vN/` |
| `curated_backlog.parquet` | `data/curated/YYYY/MM/vN/` |
| `curated_gl.parquet` | `data/curated/YYYY/MM/vN/` |
| `*.csv` (readable copies) | `data/curated_readable/YYYY/MM/vN/` |
| Monthly summary CSVs | `data/curated_readable/YYYY/MM/vN/summaries/` |
| YTD summary CSVs | `data/curated_readable/YYYY/MM/vN/ytd_summaries/` |

Version conflict check: if `vN` already exists with data, the export will not overwrite it. Set `run_version` to `auto` in config to create the next version automatically.

---

## Step 8 — Excel Report Generation

**Purpose:** Populate the Excel report template with curated data and metadata.

**Script:** `src/report.py`  
**Called by:** `run.py` pipeline runner

**How it works:**

- Reads the template from `templates/v{template_version}/`
- Replaces placeholders: `[REPORT_MONTH]`, `[GENERATED_AT]`, `[RUN_VERSION]`
- Populates each template sheet from the corresponding curated CSV
- Applies formatting: currency columns, percentage columns, date columns, alternating row fills
- Saves output to `output/YYYY/MM/vN/financial_report_YYYY_MM_vN.xlsx`

**Assumptions:**
- The Excel template must exist at `templates/v{template_version}/` before this step runs.
- Pivot refresh and final pivot filter updates are a planned future step; currently not automated.

---

## Step 9 — Manifest

**Purpose:** Write a complete audit trail for the run.

**Script:** `src/manifest.py`  
**Called by:** `run.py` at the end of every run

**Output:** `output/YYYY/MM/vN/report_meta.json`

**Contents:** input filenames and SHA-256 hashes, promote log reference, row counts per table, control totals (revenue sum, YTD revenue sum), validation error/warning counts, run version, run timestamp, pipeline duration, git commit hash.

---

## Step 10 — Finalize (Manual)

**Purpose:** Lock the month's curated output as the permanent YTD source for future months.

**Script:** `src/finalize.py`  
**Entry point:** `python src/run.py finalize` or menu option 4

**How it works:**

- Copies `data/curated/YYYY/MM/vN/` → `data/finalized/YYYY/MM/`
- Once finalized, this month's data contributes to YTD calculations in all future months
- Records a `finalized_meta.json` with the source version and timestamp

Run this step only after you have reviewed and approved the Excel report.

---

## Entry Points Summary

| Command | What it runs |
|---------|-------------|
| `python src/run.py menu` | Interactive menu (default when launched via `launch.bat`) |
| `python src/run.py download` | Step 1: download QAD files |
| `python src/run.py promote` | Step 2: promote raw_temp → raw |
| `python src/run.py validate` | Step 4: validate raw files only |
| `python src/run.py run` | Steps 3–9: snapshot → validate → transform → export → report → manifest |
| `python src/run.py finalize` | Step 10: lock finalized snapshot |
| `python src/run.py snapshot` | Snapshot mappings only |
| `python src/run.py rerun` | Re-run with auto-incremented version |
| `python src/run.py status` | Show run history |
| `python src/run.py anonymize` | Anonymise raw data for sharing |
| `launch.bat` | Windows launcher: activates venv, opens interactive menu |

---

## Key Assumptions

- QAD is the source for revenue, backlog, and item-cost data. GL data is sourced manually or separately.
- All domains (HSIOUSA, HSIOCAN, HSIOCHN, HSIOCFC, HSIOIN, HSIOVTNM) report in local currency; the FX rate in config converts to the reporting currency.
- Mapping files (`mappings/current/*.xlsx`) must be maintained by the analyst before each run.
- The Excel report template (`templates/v{N}/`) must exist before the report step runs.
- Pivot refresh and final pivot filter updates in the output workbook are not yet automated; they are a planned future addition.
- `src/transform.py` is the legacy DuckDB path kept as a utility library; `src/run_sqlmesh.py` is the active path. Do not add new logic to `transform.py`.
