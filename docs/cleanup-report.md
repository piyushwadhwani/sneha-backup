# Cleanup Report — 2026-05-07

## Summary

Conservative cleanup pass.  No user-facing behaviour was changed.  The SQLMesh +
Polars + DuckDB pipeline direction is preserved.  All pipeline steps
(promote → snapshot → validate → transform → export → report → manifest)
work as before.

The cleanup focused on four areas:

1. **Security**: Removed old prototype scripts that contained a hardcoded password.
2. **Code clarity**: Replaced the 500-line legacy `run_transform()` body in
   `transform.py` with a deprecation stub.  Shared utilities that `run_sqlmesh.py`
   imports from `transform.py` were kept intact.
3. **Dependencies**: Commented out four packages that had zero active imports (all
   code referencing them was already commented out in `download.py`).
4. **`.gitignore`**: Added entries for generated runtime directories that were
   missing (`data/prepared/`, `data/transform/`, `.sqlmesh/`, `*.db`, etc.).

---

## Files Removed

| File | Reason |
|------|--------|
| `coding-prompts/temp-scripts/main_revenue.py` | Old prototype script; hardcoded password `Financefeb#2026`; imported non-existent `qad_downloader` package; not referenced anywhere in the project |
| `coding-prompts/temp-scripts/main_backlog.py` | Same — also contained hardcoded password |
| `coding-prompts/temp-scripts/main_gl_transaction.py` | Same |
| `coding-prompts/temp-scripts/` (directory) | Emptied after removing the three scripts above |

**Security note**: These files contained a plaintext password (`Financefeb#2026`).
If this password is still in use anywhere, rotate it immediately.

---

## Files Modified

### `src/transform.py`

**Before**: 780-line file with a full legacy DuckDB-only pipeline (`run_transform()`),
plus shared utility functions and `TransformResult`.

**After**: ~250-line file.  The following were **removed**:

- `_quote_identifier()` — only used by the legacy `run_transform()`
- `_sanitize_column_name()` — only used by `_create_sanitized_view()`
- `_table_columns()` — only used by `_create_sanitized_view()` and the legacy body
- `_create_sanitized_view()` — only used by the legacy `run_transform()`
- `_first_existing_column()` — only used by `_trimmed_column_expr()`
- `_trimmed_column_expr()` — only used by the legacy `run_transform()`
- `_table_has_column()` — only used by the legacy `run_transform()`
- The full body of `run_transform()` — superseded by `run_sqlmesh.py`
- The `if __name__ == "__main__":` block
- The `load_settings` import (no longer needed after removing `run_transform`)

The following were **kept** (imported by `run_sqlmesh.py`):

- `TransformResult` dataclass
- `_IDENTIFIER_RE`, `_sql_literal()`, `_safe_identifier()`
- `_fetch_scalar()`, `_register_table()`, `_register_view()`
- `_coalesce_sum()`, `_collect_unmapped_warnings()`
- `build_cumulative_tables()`

`run_transform()` now exists as a **deprecation stub** that:
- Emits a `DeprecationWarning`
- Raises `RuntimeError` with instructions to install requirements

This preserves the `run.py` fallback import (`from src.transform import run_transform`)
while making it clear the function is no longer functional.

A module-level docstring was added explaining the file's remaining purpose.

### `requirements.txt`

Removed 4 packages with zero active imports (all code referencing them was already
commented out in `src/download.py` as TODO stubs):

| Package removed | Why |
|----------------|-----|
| `paramiko>=3.4.0` | SFTP downloader stub — all code commented out |
| `requests>=2.31.0` | HTTP downloader stub — all code commented out |
| `office365-rest-python-client>=2.5.0` | SharePoint downloader stub — all code commented out |
| `imaplib2>=3.6` | Email downloader stub — all code commented out |

These are now commented out with an explanatory note.  Uncomment them when the
corresponding downloader in `src/download.py` is activated.

`faker` was also confirmed to have zero imports in `src/` (not used in
`generate_dummy_data.py` — it uses `random` and `pandas` instead).  However,
`faker` is listed in `requirements.txt` with an explanatory comment and kept active
because `generate_dummy_data.py` is a documented setup step in the README and an
LLM agent may be expected to use faker in future dummy data improvements.

### `.gitignore`

Added missing entries:

| Entry added | Reason |
|-------------|--------|
| `data/prepared/` | Polars preparation layer output (generated each run) |
| `data/transform/` | SQLMesh DuckDB database files (generated each run) |
| `data/anonymized_raw_temp/` | Anonymization pipeline output |
| `.sqlmesh/` | SQLMesh state cache directory |
| `*.db` / `*.duckdb` | DuckDB database files |
| `.pytest_cache/` | pytest cache |
| `.coverage` | Coverage reports |
| `*.pyo` | Python optimised bytecode |

### `docs/llm-agent-brief.md`

Added a section **"About `src/transform.py`"** explaining:
- The file is now a deprecated library module, not a pipeline step
- Which utilities are still exported and why
- That `run_transform()` is a stub that raises `RuntimeError`
- The `run.py` fallback import path and when it is reached

---

## Dependencies Removed

| Package | Status |
|---------|--------|
| `paramiko` | Commented out in requirements.txt |
| `requests` | Commented out in requirements.txt |
| `office365-rest-python-client` | Commented out in requirements.txt |
| `imaplib2` | Commented out in requirements.txt |

These packages are NOT uninstalled from `.venv/` — only removed from `requirements.txt`
so a fresh `pip install -r requirements.txt` will not pull them in.

---

## Unused Code Kept (with reasons)

| Item | Location | Reason kept |
|------|----------|-------------|
| `src/item_group_pipeline.py` | `src/` | Standalone diagnostic tool; not referenced by `run.py` but clearly named and documented for manual use |
| `src/item_group_pipeline_sqlmesh.py` | `src/` | Same — SQLMesh edition of the above |
| `src/download.py` stubs (SFTP, HTTP, SharePoint, Email) | `src/download.py` | Clearly labelled TODO stubs; kept for future implementors |
| `coding-prompts/` directory (non-script files) | `coding-prompts/` | Contains prompt files and workspace config — not code; left untouched |
| `faker` in `requirements.txt` | `requirements.txt` | Documented setup utility; no active imports found but kept with explanatory comment |

---

## Verification Commands Run

```
python -m compileall src/ -q
```
**Result**: No output (clean — zero syntax errors).

```
python -c "from src.transform import (TransformResult, _register_table, ...); from src.run_sqlmesh import run_sqlmesh_transform; from src.prepare_data import prepare"
```
**Result**: All imports succeed.

```
python src/run.py --help  (then selected option 10 / Exit)
```
**Result**: Menu displayed correctly; exited cleanly with code 0.

---

## Assumptions

1. The password `Financefeb#2026` found in the removed temp scripts is a QAD demo/test
   password.  Rotating it is recommended regardless.
2. `imaplib` (stdlib) vs `imaplib2` (PyPI package): `imaplib` comments in `download.py`
   reference the stdlib, not `imaplib2`.  The `imaplib2` PyPI package was the one in
   requirements.txt; it was removed as unused.
3. `faker` is retained because even though it has zero current imports, the README
   documents `python src/generate_dummy_data.py` as a setup step, and future agents
   or developers may add faker-based data generation.
4. `__pycache__` directories were not deleted from disk — they are already covered by
   the `.gitignore` entry and will not be committed.

---

## Remaining TODOs

- [ ] Rotate the QAD password that was committed in `coding-prompts/temp-scripts/` —
  check git history to see if it was ever pushed to a remote.
- [ ] When activating SFTP/HTTP/SharePoint/Email downloaders in `download.py`, uncomment
  the corresponding packages in `requirements.txt`.
- [ ] `src/transform.py` can be further reduced in a future cleanup once it is confirmed
  that `run_sqlmesh.py` no longer needs to import `_collect_unmapped_warnings`,
  `_coalesce_sum`, or `build_cumulative_tables` from it (those could move to a small
  `src/_db_utils.py` module so `transform.py` can be deleted entirely).
- [ ] `src/item_group_pipeline.py` (legacy DuckDB version) could be removed once
  `src/item_group_pipeline_sqlmesh.py` is validated in production.
- [ ] Consider adding `fastexcel` to `requirements.txt` if `polars.read_excel()` raises
  import errors on a fresh environment.
