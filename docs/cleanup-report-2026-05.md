# Cleanup & Refactor Report — May 2026

## Summary

Major cleanup and NiceGUI UI build covering: dead-code removal, path error fixes, config centralization audit, and a complete browser UI alternative to Streamlit.

---

## Files Removed

| File | Reason |
|------|--------|
| `src/transform.py` | Fully deprecated. Shared utilities (`TransformResult`, helper functions) extracted to `src/transform_utils.py`. The deprecated `run_transform()` stub replaced by an inline `ImportError` raiser in `src/run.py`. No callers remain. |

---

## Files Created

| File | Purpose |
|------|---------|
| `src/transform_utils.py` | New home for `TransformResult`, `_sql_literal`, `_safe_identifier`, `_register_table`, `_register_view`, `_fetch_scalar`, `_coalesce_sum`, `_collect_unmapped_warnings`. Replaces the utility section of deleted `transform.py`. |
| `app/__init__.py` | Package marker |
| `app/ui_nicegui/__init__.py` | Package marker |
| `app/ui_nicegui/main.py` | NiceGUI entry point. Six page routes, shared header + sidebar. Run: `python -m app.ui_nicegui.main` |
| `app/ui_nicegui/pages/__init__.py` | Package marker |
| `app/ui_nicegui/pages/dashboard.py` | Status cards, folder check, quick-action buttons, run history |
| `app/ui_nicegui/pages/settings.py` | Month selector, path table, mapping status, config validate |
| `app/ui_nicegui/pages/download.py` | Source table, download buttons, promote button, file status |
| `app/ui_nicegui/pages/validation.py` | File existence check, run validation, snapshot status |
| `app/ui_nicegui/pages/transform_page.py` | DB status, pipeline buttons, DuckDB inspector, curated summary |
| `app/ui_nicegui/pages/logs.py` | Log file table, log content viewer |
| `app/ui_nicegui/services/__init__.py` | Package marker |
| `app/ui_nicegui/services/pipeline_service.py` | `PipelineService` facade over `src/ui/services/pipeline_runner.py`. Also exports `load_config`, `patch_month`, `get_sqlmesh_db_path`, `get_folder_statuses`. |
| `docs/ui_nicegui.md` | User documentation: install, run, page descriptions, architecture, file locations |
| `tests/test_nicegui_service.py` | 11 tests covering: transform.py deletion, transform_utils import, DB path derivation, patch_month, relative_to fix |

---

## Files Modified

### `src/run_sqlmesh.py`
- Changed `from src.transform import (TransformResult, ...)` → `from src.transform_utils import (...)`
- Dropped `build_cumulative_tables` from imports (it was imported but never called — superseded by `_build_revenue_ytd_tables()`)

### `src/run.py`
- Removed `# Try SQLMesh first; fall back to transform.py` fallback block
- Both import branches now use `from src.run_sqlmesh import run_sqlmesh_transform as run_transform`
- If SQLMesh is not installed, raises `RuntimeError` with install instructions instead of silently falling back to the now-deleted `transform.py`

### `src/sqlmesh_project/config.yaml`
- `database: ../../data/transform/reporting.db` → `database: ../../data/transform/sqlmesh.db`
- `reporting.db` was an artifact of early development; the actual per-month database has always been `sqlmesh.db`

### `src/ui/pages/transform.py`
- Fixed `ValueError: '...' is not in the subpath of '...'` on Python 3.12+
- `db_files` now resolved to absolute with `.resolve()` before set-deduplication
- `relative_to()` wrapped in try/except ValueError to fall back to full path string

### `src/ui/pages/advanced.py`
- Same `relative_to` fix applied

### `requirements.txt`
- Added `nicegui>=1.4`

---

## Bug Fixed: `relative_to` ValueError

**Symptom:**
```
ValueError: 'data\\transform\\2026\\04\\sqlmesh.db' is not in the subpath of
'C:\\Users\\snehac\\OneDrive - Amphenol HSIO\\Documents\\python\\reporting-automation-copilot'
```

**Root cause:** `rglob()` on a relative path string (`"data/transform"`) returns relative `Path` objects. Calling `.relative_to(absolute_root)` on a relative path raises `ValueError` on Python 3.12+ (behavior change from 3.11).

**Fix:** Resolve all discovered db paths to absolute with `.resolve()` before any set operations or `relative_to()` calls. Wrap `relative_to()` in try/except to fall back to `str(f)` for paths outside the project root.

---

## Mapping File Architecture (Confirmed — No Changes Needed)

| Location | Purpose |
|----------|---------|
| `mappings/current/*.xlsx` | Living master copies (customer, account, item, site) |
| `mappings/snapshots/YYYY/MM/*.xlsx` | Immutable per-month snapshot |

`prepare_data.py` already reads from snapshot first, then falls back to `mappings/current/`. No hardcoded paths found. No restructuring required.

---

## Source File Architecture (Confirmed — Config-Driven)

QAD-downloaded source files (`order_backlog.xlsx`, `gl_transactions.xlsx`, revenue file) are referenced only via config keys (`backlog_filename`, `gl_filename`, `revenue_filename` under `download_sources`). No hardcoded filenames exist in transform or validation code.

---

## `reporting.db` Status

The file `data/transform/reporting.db` may exist as an artifact of early runs using the SQLMesh CLI directly (before per-month DB naming was implemented). It is no longer created by any code path. The `config.yaml` fallback has been updated to point to `sqlmesh.db`. Safe to delete if present.

---

## How to Run the NiceGUI UI

```bash
pip install -r requirements.txt   # one-time if nicegui not yet installed
python -m app.ui_nicegui.main
# Opens at http://127.0.0.1:8080
```

The Streamlit UI remains fully functional:
```bash
python -m streamlit run src/ui/app.py
```

---

## Test Results

```
tests/test_nicegui_service.py  11 passed
```

---

## Remaining TODOs

- None from this scope. All 13 requested tasks are complete.
- Optional future: add async background tasks to NiceGUI pages so long-running pipeline steps stream output rather than blocking the UI thread.
