# Monthly Runbook

This document is the step-by-step guide for running the monthly reporting pipeline. It is written for the analyst who runs the pipeline each month.

---

## High-Level Monthly Process

```
1. Receive / download raw files from QAD
2. Place files in raw_temp and promote them
3. Update config for the new month
4. Run the full pipeline
5. Review the Excel report
6. Fix any issues and re-run if needed
7. Finalize the month
```

---

## Expected Folder Structure

Before starting, confirm the following folders exist or will be created by the pipeline:

```
data/
├── raw_temp/YYYY/MM/          ← drop new files here (or use Download)
├── raw/YYYY/MM/               ← created by Promote step
├── prepared/YYYY/MM/          ← created by Transform step (prepare_data)
├── transform/YYYY/MM/         ← created by Transform step (SQLMesh)
├── curated/YYYY/MM/v1/        ← created by Export step
├── curated_readable/YYYY/MM/v1/ ← created by Export step
└── finalized/YYYY/MM/         ← created by Finalize step

mappings/
├── current/                   ← keep this up to date before each run
└── snapshots/YYYY/MM/         ← created by Snapshot step

output/YYYY/MM/v1/             ← Excel report + report_meta.json

logs/YYYY/MM/                  ← run logs
```

Replace `YYYY` with the four-digit year and `MM` with the two-digit month (e.g. `2026/05` for May 2026).

---

## Step-by-Step Instructions

### Before You Start

- [ ] Confirm the mapping files in `mappings/current/` are up to date (new customers, items, accounts)
- [ ] Confirm you have QAD access if using automated download
- [ ] Open `config/settings.xlsx` → **Run Settings** sheet and set:
  - `report_month`: e.g. `2026-05`
  - `run_version`: `auto` (to auto-increment) or `1` for a fresh month
  - `fx_rate`: current month's exchange rate
  - `template_version`: leave as `1` unless the template changed

---

### Step 1: Get the Raw Files

**Option A — Automated QAD download:**
```
launch.bat → Option 1 (Download)
```
or
```bash
python src/run.py download
```
Files land in `data/raw_temp/YYYY/MM/`.

**Option B — Manual:**
Copy the files yourself to `data/raw_temp/YYYY/MM/`. Ensure file names match the expected names shown in `config/pipeline.yaml` under `download_sources`.

---

### Step 2: Promote Files

Move files from `raw_temp` to `raw` (creates SHA-256 hashes and a promote log):

```
launch.bat → Option 2 (Promote)
```
or
```bash
python src/run.py promote
```

After this step, `data/raw/YYYY/MM/promote_log.json` should exist.

---

### Step 3: Run the Full Pipeline

```
launch.bat → Option 3 (Run)
```
or
```bash
python src/run.py run
```

This runs the following sub-steps automatically:
1. **Snapshot** — freezes mapping files to `mappings/snapshots/YYYY/MM/`
2. **Validate** — checks raw files for completeness and schema compliance
3. **Transform** — runs SQLMesh models, materialises DuckDB tables
4. **Export** — writes curated Parquet and CSV files
5. **Report** — populates the Excel template
6. **Manifest** — writes `report_meta.json`

Expected runtime: 2–10 minutes depending on data volume.

---

### Step 4: Review the Output

Open the Excel report:
```
output/YYYY/MM/v1/financial_report_YYYY_MM_v1.xlsx
```

Check:
- [ ] Row counts look reasonable (compare to last month's report)
- [ ] Control totals in the manifest match expectations: `output/YYYY/MM/v1/report_meta.json`
- [ ] No unexpected zeros or blanks in key revenue columns
- [ ] Pivot tables (if present) show current month data

---

### Step 5: Fix Issues and Re-run (if needed)

If the report has problems:

1. Fix the underlying issue (update a mapping file, correct a raw file, adjust config)
2. Re-run — the pipeline will create `v2` automatically if `run_version` is set to `auto`:

```bash
python src/run.py rerun
```
or
```
launch.bat → Option 3 (Run) again
```

---

### Step 6: Finalize

Once you are satisfied with the report, lock the month:

```bash
python src/run.py finalize
```
or
```
launch.bat → Option 4 (Finalize)
```

This copies the curated data to `data/finalized/YYYY/MM/` for use in future YTD calculations. **Do not finalize until the report is approved** — finalized data cannot be easily reversed.

---

## Commands Reference

### Commands Available Now

| Command | Description |
|---------|-------------|
| `python src/run.py menu` | Open interactive menu |
| `python src/run.py download` | Download QAD files to raw_temp |
| `python src/run.py promote` | Promote raw_temp → raw |
| `python src/run.py validate` | Validate raw files only (no transform) |
| `python src/run.py run` | Full pipeline: snapshot → validate → transform → export → report → manifest |
| `python src/run.py rerun` | Re-run with next version number |
| `python src/run.py finalize` | Lock month for YTD |
| `python src/run.py snapshot` | Snapshot mappings only |
| `python src/run.py status` | Show run history for configured month |
| `python src/run.py config show` | Print resolved config |
| `python src/run.py config validate` | Validate config file without running |
| `python src/run.py anonymize` | Anonymise raw data for safe sharing |
| `launch.bat` | Windows launcher (activates venv, opens menu) |

### Commands Planned for Future Steps

These commands do not exist yet but are planned additions:

| Command (planned) | Description |
|-------------------|-------------|
| `python src/load_dev_db.py --month YYYY-MM` | Load current month's prepared Parquet files into `data/dev/reporting_dev.duckdb` for interactive SQL exploration in DBeaver |
| `python src/run.py refresh-pivots` | Open the output Excel workbook, refresh all pivot tables, update pivot filters for the current month, and save the final report |

---

## Troubleshooting Checklist

### "Required file missing"
- [ ] Did you run the Promote step?
- [ ] Are the file names in `raw_temp` exactly as expected? Check `config/pipeline.yaml` → `download_sources` for expected filenames.
- [ ] Did the QAD download actually complete? Check `data/raw_temp/YYYY/MM/` for the file.

### "Column mismatch"
- [ ] Has the QAD export format changed? Open the raw file and compare actual column headers against the expected columns shown in the error.
- [ ] Is the correct sheet selected? Check `EXCEL_DATA_SHEET` in config.

### "Row count below minimum"
- [ ] Does the QAD export cover the full month? Check the date range used in the QAD filter.
- [ ] Was the export accidentally filtered to a subset of domains or sites?

### "UNMAPPED rows in stg_revenue"
- [ ] Open `mappings/current/` and add the missing customer/item/account codes.
- [ ] Re-run the Snapshot step (the pipeline will use the updated mappings): `python src/run.py snapshot`
- [ ] Re-run the full pipeline.

### "SQLMesh plan failed"
- [ ] Check the log in `logs/YYYY/MM/` for the specific error.
- [ ] If a model name is mentioned (e.g. `mart_sqldb`), open that SQL file in `src/sqlmesh_project/models/` and inspect the logic.
- [ ] Connect to `data/dev/reporting_dev.duckdb` in DBeaver and run the failing SELECT manually to isolate the issue. See [database_development_workflow.md](database_development_workflow.md).
- [ ] Delete `data/transform/YYYY/MM/sqlmesh.db` to force a clean re-run: `del data\transform\YYYY\MM\sqlmesh.db`

### "Version already exists"
- [ ] Set `run_version` to `auto` in `config/settings.xlsx` → Run Settings.
- [ ] Or use `python src/run.py rerun` which increments automatically.

### "Snapshot already exists"
- [ ] The mapping snapshot for this month already exists. If you intentionally updated the mappings and want a new snapshot, delete `mappings/snapshots/YYYY/MM/` first.
- [ ] Do not delete the snapshot if the pipeline has already been finalized for this month.

### "DuckDB database is locked"
- [ ] Another process is holding the database open (e.g. DBeaver with an active connection to `sqlmesh.db`).
- [ ] Close the DBeaver connection to `data/transform/YYYY/MM/sqlmesh.db` and re-run.
- [ ] Only one process can write to a DuckDB file at a time.

### Pipeline ran but Excel report looks wrong
- [ ] Check `output/YYYY/MM/v1/report_meta.json` for control totals (revenue sum, row counts).
- [ ] Compare control totals against prior month to identify which dataset looks off.
- [ ] Open `data/curated_readable/YYYY/MM/v1/summaries/` to see the intermediate CSV summaries that feed the report.
- [ ] If you need to debug a specific join, load the dev database and inspect in DBeaver. See [database_development_workflow.md](database_development_workflow.md).

---

## Log Files

Run logs are written to:
```
logs/YYYY/MM/run_YYYY_MM_DD_HH_MM_SS.log
```

SQLMesh-specific logs:
```
src/sqlmesh_project/logs/sqlmesh_YYYY_MM_DD_HH_MM_SS.log
```

Both are plain text and can be opened in any text editor.

---

## Config Quick Reference

| Setting | Location | Effect |
|---------|----------|--------|
| `report_month` | `config/settings.xlsx` → Run Settings | Drives all folder paths and date filters |
| `run_version` | `config/settings.xlsx` → Run Settings | Set to `auto` for auto-increment, or `1` for a fresh run |
| `fx_rate` | `config/settings.xlsx` → Run Settings | CAD→USD conversion rate used in `mart_sqldb` |
| `template_version` | `config/settings.xlsx` → Run Settings | Selects template from `templates/v{N}/` |
| `minimum_revenue_rows` | `config/settings.xlsx` → Validation Thresholds | Fails validation if revenue row count is below this |
| Source enabled/disabled | `config/settings.xlsx` → Download Sources | Controls which QAD sources are active |
