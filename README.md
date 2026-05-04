# Reporting Automation

## Overview

This repository bootstraps a monthly reporting workspace for QAD source files, mapping workbooks, curated datasets, and finalized month-end snapshots. The scaffold includes a one-time bootstrap script, a version-aware configuration loader, platform launchers, and helper scripts for generating sample input files.

## Prerequisites

- Python 3.10 or newer
- Access to run `python` from the project root
- Permission to create a local virtual environment in `.venv/`

## First-Time Setup

1. Run `python bootstrap.py`
2. Run `python src/generate_dummy_data.py`
3. Double-click `launch.bat` on Windows or `launch.sh` on Mac/Linux

The bootstrap step creates `.venv/`, installs dependencies, and creates `config/settings.xlsx` if it does not already exist.

## Monthly Workflow

1. Update `Report Month` in the `Run Settings` sheet of `config/settings.xlsx`
2. Copy monthly QAD downloads into `data/raw_temp/YYYY/MM/`
3. Start the launcher and choose:
   - Option 1 to promote raw files into `data/raw/YYYY/MM/`
   - Option 2 to prepare the versioned pipeline folders for the run

## Mid-Month Refresh

1. Replace the QAD files in `data/raw_temp/YYYY/MM/`
2. Run launcher option 1 again
3. Run launcher option 2 again

Each rerun increments the version folder name (`v1`, `v2`, and so on) when `Run Version` is set to `auto`.

## Folder Structure

```text
config/
data/
  curated/
  curated_readable/
  finalized/
  raw/
  raw_temp/
logs/
mappings/
  current/
  snapshots/
output/
src/
templates/
  v1/
```

## CLI Reference

- `python bootstrap.py`: create `.venv/`, install requirements, and create `config/settings.xlsx`
- `python src/generate_dummy_data.py`: create sample QAD source workbooks and mapping files for the configured month
- `python src/run.py menu`: open the text menu used by the launchers
- `python src/run.py promote`: copy files from `data/raw_temp/YYYY/MM/` into `data/raw/YYYY/MM/`
- `python src/run.py run`: create versioned curated/output folders and append a run log entry
- `python src/run.py finalize`: copy current raw files into the finalized month folder