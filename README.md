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
- Enabled QAD rows are batched into one Playwright session: one browser launch, one login, multiple file downloads.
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

### QAD global settings sheet (qad_settings)

Instead of duplicating common values in every Download Source row, set them once in the **qad_settings** sheet of `config/settings.xlsx`:

| Setting | Example | Description |
|---|---|---|
| `qad_url` | `https://qad.example.com` | QAD login URL used by the downloader and profile script |
| `browser_channel` | `chromium` | Playwright browser: `chromium`, `chrome`, `msedge` |
| `headless` | `false` | Default headless mode (`true`/`false`) |
| `profile_dir` | `/data/profiles/qad` | Absolute path to Chrome profile (leave blank to use env/default) |
| `download_dir` | `/data/downloads/qad` | Absolute path to download staging dir |
| `download_timeout_seconds` | `120` | Max seconds to wait for a download |
| `username_env` | `QAD_USERNAME` | Env var name holding the QAD username |
| `password_env` | `QAD_PASSWORD` | Env var name holding the QAD password |
| `username_selector` | `#username` | CSS selector for the username field |
| `password_selector` | `#password` | CSS selector for the password field |
| `submit_selector` | `button[type=submit]` | CSS selector for the login button |
| `export_button_selector` | `#export-btn` | CSS selector for the Export button |
| `download_button_selector` | `#download-btn` | CSS selector for the Download button |
| `post_login_url_contains` | `/dashboard` | URL substring expected after login |

**Precedence** (highest wins):
1. `options.*` row in the Download Sources sheet (per-file override)
2. Environment variable (e.g. `QAD_CHROME_PROFILE_DIR`, `QAD_HEADLESS`, `QAD_URL`)
3. `qad_settings` sheet value
4. Safe default

**Recommended environment variables** (set in your shell or `.env` file, never commit `.env`):

```bash
export QAD_USERNAME=your.username
export QAD_PASSWORD=yourpassword
# Optional if not set in qad_settings sheet:
export QAD_URL=https://qad.example.com
export QAD_CHROME_PROFILE_DIR=/path/to/chrome-profile
export QAD_DOWNLOAD_DIR=/path/to/downloads
export QAD_HEADLESS=false
```

### Chrome profile utility script

```bash
# Open browser to log in and save the session
python scripts/qad_chrome_profile.py create [--url URL] [--channel CHANNEL]

# Remove temporary files from the download staging directory
python scripts/qad_chrome_profile.py cleanup

# Delete the entire Chrome profile (forces fresh login)
python scripts/qad_chrome_profile.py reset

# Print all resolved paths and settings (no passwords)
python scripts/qad_chrome_profile.py paths
```