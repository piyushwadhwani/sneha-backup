# E2E Integration Test — Monthly Reporting Pipeline

## What it does

`tools/run_e2e_pipeline_test.py` runs a full local end-to-end smoke test of the monthly reporting pipeline without touching any shared infrastructure or real external systems.

It executes every pipeline stage in sequence using the same project modules as the production run:

| Step | Module called | Notes |
|------|--------------|-------|
| 1 | `src/config_loader.py` | Load `config/settings.xlsx` |
| 2 | _(context check)_ | Print resolved paths |
| 3 | `src/download.py` | **Skipped by default** |
| 4 | _(file check)_ | Verify raw source files exist |
| 5 | `src/promote.py` | Move files from `raw_temp → raw` |
| 6 | `src/snapshot.py` | Snapshot mapping files |
| 7 | `src/validate.py` | Input validation |
| 8 | `src/prepare_data.py` | Excel → Parquet (Polars layer) |
| 9 | `src/run_sqlmesh.py` | SQLMesh plan → DuckDB |
| 10 | `src/export.py` | Export curated tables |
| 11a | `src/report.py` | Build Excel report |
| 11b | `src/manifest.py` | Write `report_meta.json` |
| — | _(verify)_ | Check output artifacts exist |

No pipeline logic is duplicated — all work is done by calling existing project functions.

---

## Why download is skipped by default

The download step (`src/download.py`) uses browser automation (Playwright) or SFTP/SharePoint, which typically requires MFA or interactive login. Automating that in a test would need credential injection or a mock server. Instead, the test expects you to **pre-place files** in `data/raw_temp/YYYY/MM/` — the same directory the downloader writes to — and run the pipeline from that point onward.

Use `--include-download` only if all your download sources are non-interactive (e.g. `network_folder` or a stubbed source).

---

## Preparing test input data

Before running, ensure the raw source files for the configured report month are present:

```
data/raw_temp/YYYY/MM/
  ├── revenue.xlsx            (or the filename configured in settings.xlsx)
  ├── order_backlog.xlsx
  └── gl_transactions.xlsx
```

To find the exact expected filenames, check the `Download Sources` sheet of `config/settings.xlsx` or inspect `config["paths"]["revenue_filename"]` etc. at runtime.

You can use the anonymizer tool to generate realistic dummy data:

```bash
python -m anonymize --input data/raw/YYYY/MM/ --output data/raw_temp/YYYY/MM/
```

Or use the dummy-data generator:

```bash
python src/generate_dummy_data.py
```

---

## Running the test

### Direct execution (recommended for CI and ad-hoc use)

```bash
# Activate the virtual environment first
source .venv/bin/activate

# Default run — skip download, keep outputs
python tools/run_e2e_pipeline_test.py

# Include download step (non-interactive sources only)
python tools/run_e2e_pipeline_test.py --include-download

# Dry-run — print steps without touching files
python tools/run_e2e_pipeline_test.py --dry-run

# Verbose output (shows per-step detail, warnings, resolved paths)
python tools/run_e2e_pipeline_test.py --verbose

# Clean up generated output folders after the run
python tools/run_e2e_pipeline_test.py --no-keep-output

# Custom settings file and JSON summary output
python tools/run_e2e_pipeline_test.py --settings config/settings.xlsx --summary-output /tmp/e2e_result.json
```

### Via pytest (integration marker)

```bash
# Run all integration tests
RUN_E2E_PIPELINE_TEST=1 pytest tests/integration/ -m integration -v

# With live log output
RUN_E2E_PIPELINE_TEST=1 pytest tests/integration/ -m integration -v --log-cli-level=INFO

# Dry-run test only (no data required)
RUN_E2E_PIPELINE_TEST=1 pytest tests/integration/test_e2e_pipeline.py::test_e2e_pipeline_dry_run -v
```

Integration tests are **skipped** unless `RUN_E2E_PIPELINE_TEST=1` is set, so they never block routine `pytest` runs.

---

## Flags reference

| Flag | Default | Description |
|------|---------|-------------|
| `--skip-download` | `True` | Skip download (default) |
| `--include-download` | `False` | Attempt download step |
| `--dry-run` | `False` | Print steps without modifying files |
| `--keep-output` | `True` | Keep generated output after the test |
| `--no-keep-output` | `False` | Remove version output folders after the test |
| `--verbose` / `-v` | `False` | Detailed per-step logging |
| `--settings` | `config/settings.xlsx` | Path to settings file |
| `--summary-output` | _(auto)_ | Write JSON summary to this path |

---

## Exit codes

| Code | Meaning |
|------|---------|
| `0` | All steps passed |
| `1` | One or more steps failed |
| `2` | Argument or config error |

---

## Interpreting results

### Pass output
```
================================================================
  E2E Pipeline Test — month: 2025-01
================================================================
  PASS  Load config  (0.1s)
  SKIP  Download raw data  — use --include-download to attempt
  PASS  Check raw data available  (0.0s)
  PASS  Promote raw files  (0.2s)
  PASS  Snapshot mapping files  (0.1s)
  PASS  Validate inputs  (0.3s)
  PASS  Prepare data (Excel → Parquet)  (2.1s)
  PASS  Run SQLMesh transformations  (12.4s)
  PASS  Export outputs  (1.8s)
  PASS  Generate report  (3.2s)
  PASS  Write manifest  (0.1s)
  PASS  Verify output artifacts  (0.0s)
================================================================
  E2E pipeline test PASSED  Total: 20.3s
```

### Fail output
```
  FAIL  Validate inputs  (0.2s)  — Validation failed: ...
```
The failing step and its error message are shown inline. Check the step's detail line and, with `--verbose`, the full traceback.

---

## Output locations

After a successful test run (without `--no-keep-output`), generated files are in:

```
data/raw/YYYY/MM/          # promoted source files
data/prepared/YYYY/MM/     # Polars Parquet intermediates
data/transform/YYYY/MM/    # SQLMesh DuckDB file (sqlmesh.db)
data/curated/YYYY/MM/vN/   # curated Parquet + summary CSVs
data/curated_readable/YYYY/MM/vN/   # readable CSVs
output/YYYY/MM/vN/         # Excel report + report_meta.json + e2e_test_summary.json
mappings/snapshots/YYYY/MM/ # snapshot of mapping files
```

These paths follow the same layout as a production run. Using `--no-keep-output` removes only the version-specific output folders (`curated/.../vN`, `curated_readable/.../vN`, `output/.../vN`), not raw or finalized data.

---

## Cleanup

To remove all test-generated transform artifacts:
```bash
rm -rf data/prepared/ data/transform/
```

These directories are in `.gitignore` and safe to delete. The SQLMesh state cache is also gitignored:
```bash
rm -rf .sqlmesh/
```

---

## Known limitations

1. **Download requires manual data placement** — MFA-protected sources (QAD browser automation, SharePoint) cannot be automated without credential injection.
2. **SQLMesh state** — SQLMesh stores state in `.sqlmesh/`. If models change between test runs, a full re-plan may be needed. Delete `.sqlmesh/` and `data/transform/` to force a clean run.
3. **Version conflict** — If the same report month is run twice with the same `run_version`, `ExportVersionConflictError` is raised. Either delete the prior output version folder or increment `run_version` in `settings.xlsx`.
4. **Parallel runs** — Running two test instances for the same month simultaneously is not supported; they share the same DuckDB file.
5. **Report generation** — `run_report()` requires an Excel template in `templates/`. If the template is missing, this step fails but the test marks it as a partial failure rather than aborting.
