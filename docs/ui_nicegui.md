# NiceGUI UI — Reporting Automation

## Overview

The NiceGUI UI is the recommended browser-based interface for the reporting automation pipeline. It runs as a local web server (Python process only — no Node, npm, or frontend build step required) and wraps the existing CLI automation code without duplicating any business logic.

The Streamlit UI (`src/ui/`) remains available and is unchanged. The NiceGUI UI (`app/ui_nicegui/`) is an alternative entry point.

## Installation

```bash
pip install -r requirements.txt
```

This installs `nicegui>=1.4` along with all other dependencies.

## Running

```bash
# Recommended
python -m app.ui_nicegui.main

# Alternative (same result)
python app/ui_nicegui/main.py
```

Opens automatically at **http://127.0.0.1:8080**.

## Pages

### Dashboard (`/`)
- Summary status cards: active month, pipeline last-run status, promote status, SQLMesh DB existence.
- Folder status table: checks that `data/raw`, `data/prepared`, `data/transform`, and `data/output` directories exist for the configured month.
- Quick-action buttons: Run Validation, Run Full Pipeline.
- Run history: last 10 log files listed with timestamps.

### Settings (`/settings`)
- Month selector — changes the active reporting month for the current session.
- Transform parameter table — shows `skip_snapshot`, `cumulative.revenue.enabled`, and other config flags.
- Configured paths table — shows all resolved paths from `config/settings.xlsx`.
- Mapping file status — shows which files exist under `mappings/current/`.
- Config validate button — verifies the config loads without error.

Supports `?month=YYYY-MM` query string to pre-set the month from a URL.

### Download (`/download`)
- Configured download sources table (from `Download Sources` tab in `config/settings.xlsx`).
- "Download All" button — runs `python -m src.run download --month YYYY-MM`.
- Per-source buttons for individual QAD downloads.
- "Promote" button — promotes files from `data/raw_temp/` to `data/raw/YYYY/MM/`.
- File status tables for `raw_temp` and `raw` directories.

### Validation (`/validation`)
- **Required File Status** — static check (no subprocess) verifying that each configured source file exists in `data/raw/YYYY/MM/`.
- **Run Full Validation** button — runs `python -m src.run validate --month YYYY-MM` and streams output.
- **Mapping Snapshot** status — shows when the snapshot was taken and how many files it contains.

### Transform (`/transform`)
- SQLMesh DB status — shows whether `data/transform/YYYY/MM/sqlmesh.db` exists.
- Pipeline action buttons:
  - **Run Full Pipeline** — runs all steps (snapshot + prepare + SQLMesh run + finalize).
  - **Re-run (skip snapshot)** — skips the mapping snapshot step.
  - **Snapshot Mappings Only** — only snapshots `mappings/current/` to `mappings/snapshots/YYYY/MM/`.
  - **Finalize Month** — marks the month as complete (writes `finalized.json`).
- **DuckDB Table Inspector** — select any table from the database and preview N rows.
- **Curated Table Summary** — shows row counts for `curated_revenue`, `mart_sqldb`, `curated_revenue_monthly`, `curated_revenue_ytd`.

### Logs (`/logs`)
- Sortable table of the 50 most recent log files (file name, month, version, size, modified date).
- Click a row then "Load Selected Log" to view the last 300 lines inline.

## Architecture

```
app/
  ui_nicegui/
    main.py                  # Entry point; @ui.page routes; shared header + sidebar
    pages/
      dashboard.py
      settings.py
      download.py
      validation.py
      transform_page.py
      logs.py
    services/
      pipeline_service.py    # Thin facade over src/ui/services/pipeline_runner.py
```

### Service Layer

`PipelineService` (in `app/ui_nicegui/services/pipeline_service.py`) delegates all pipeline work to `src/ui/services/pipeline_runner.py`. No business logic lives in the UI pages; they call service methods and display results.

`load_config()` and `patch_month()` are re-exported from `pipeline_service.py` for convenience in `main.py`.

### No Duplicated Logic

All transformation, validation, download, and finalization logic lives in `src/`. The UI calls the existing CLI entry points via subprocess (through `PipelineRunner`). The NiceGUI layer is purely a presentation wrapper.

## Required Files

| File | Purpose |
|------|---------|
| `config/settings.xlsx` | Master config: month, paths, download sources, transform parameters |
| `mappings/current/*.xlsx` | Master mapping files (customer, account, item, site) |
| `data/raw/YYYY/MM/*.xlsx` | QAD-downloaded source files (revenue, backlog, GL) |

## Mapping File Locations

| Location | Purpose |
|----------|---------|
| `mappings/current/` | Living master copies — edit these |
| `mappings/snapshots/YYYY/MM/` | Immutable per-month snapshot (created at pipeline start) |

## SQLMesh Transform

Running "Run Full Pipeline" from the Transform page calls:

```
python -m src.run transform --month YYYY-MM
```

This executes (in order):
1. Snapshot `mappings/current/` → `mappings/snapshots/YYYY/MM/`
2. `prepare_data.py` — convert raw Excel → Parquet
3. SQLMesh `run` — build all models into `data/transform/YYYY/MM/sqlmesh.db`
4. Build YTD incremental tables (`curated_revenue_monthly`, `curated_revenue_ytd`)

## Changes from Previous Architecture

- **`src/transform.py` removed** — was deprecated. Shared utilities (`TransformResult`, helper functions) moved to `src/transform_utils.py`. The deprecated `run_transform()` stub was replaced by an inline ImportError raiser in `src/run.py`.
- **`data/transform/reporting.db` reference removed** — `src/sqlmesh_project/config.yaml` fallback database updated from `reporting.db` to `sqlmesh.db` to match actual per-month DB naming.
- **`relative_to` ValueError fixed** — `src/ui/pages/transform.py` and `src/ui/pages/advanced.py` now resolve db file paths to absolute before calling `relative_to()`, with a ValueError fallback.
