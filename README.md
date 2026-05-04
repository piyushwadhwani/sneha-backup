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
- `python src/test_download.py --month YYYY-MM [--file revenue|order_backlog|gl_transactions]`: run a download test trigger for all or selected files

## QAD Browser Downloader

- QAD browser automation lives in `src/downloaders/qad/downloader.py`.
- Source type remains `qad_playwright` in `config/settings.xlsx` under the `Download Sources` sheet.
- The downloader uses Playwright with a dedicated persistent browser profile and should normally run headed on first use because MFA/manual login may be required.
- Runtime browser artifacts are written under `runtime/` or `.runtime/` and should never be committed.
- Required environment variables (recommended names):
  - `QAD_USERNAME`
  - `QAD_PASSWORD`
  - `QAD_CHROME_PROFILE_DIR`
  - `QAD_DOWNLOAD_DIR`
- Install Playwright browser binaries with:
  - `python -m playwright install chromium`

### Optional QAD options in Download Sources

You can add extra rows using `options.<name>` in the `Setting` column for a file key, for example:

- `options.profile_dir_env`
- `options.download_dir_env`
- `options.headless_env`
- `options.login_url`
- `options.export_url`
- `options.username_env`
- `options.username_selector`
- `options.password_selector`
- `options.submit_selector`
- `options.export_button_selector`
- `options.download_button_selector`
- `options.post_login_url_contains`
- `options.download_timeout_seconds`