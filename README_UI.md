# Reporting Automation — Streamlit UI

A finance-friendly graphical interface for the monthly reporting pipeline.  
Built with [Streamlit](https://streamlit.io) — pure Python, no npm or Node required.

---

## Quick Start

```powershell
# 1. Activate the virtual environment
.\.venv\Scripts\Activate.ps1

# 2. Launch the UI
python -m streamlit run src/ui/app.py
```

The app opens automatically at **http://localhost:8501**.

---

## Prerequisites

| Requirement | Notes |
|---|---|
| Python 3.10+ | Already required by the pipeline |
| Virtual environment | Run `python bootstrap.py` once if not done |
| `config/settings.xlsx` | Must exist and be valid |
| Streamlit 1.35+ | Added to `requirements.txt` — installed by bootstrap |

Install/update dependencies:

```powershell
.\.venv\Scripts\pip install -r requirements.txt
```

---

## Project Structure

```
src/ui/
├── app.py                      # Main entry point
├── pages/
│   ├── dashboard.py            # Pipeline status overview
│   ├── configuration.py        # View and validate config
│   ├── downloads.py            # QAD download triggers
│   ├── files.py                # Promote raw_temp → raw
│   ├── transform.py            # Run pipeline, inspect DuckDB
│   ├── validation.py           # Run and review validation checks
│   ├── misship.py              # MisShip ledger management
│   ├── excel_refresh.py        # Excel report output
│   ├── anonymization.py        # Non-production anonymization
│   ├── logs.py                 # Log browsing and diagnostics
│   └── advanced.py             # Developer tools, SQL console
├── services/
│   ├── config_service.py       # Config loading wrappers
│   ├── file_service.py         # File/directory status
│   ├── log_service.py          # Log file reading
│   ├── pipeline_runner.py      # Subprocess-based pipeline execution
│   └── misship_service.py      # MisShip ledger CRUD
└── components/
    ├── status.py               # Badges, cards, banners
    └── tables.py               # Dataframe display helpers
```

---

## Configuration

The UI reads from the same `config/settings.xlsx` the CLI uses.  
No separate UI config file is needed.

**To change the reporting month:** use the sidebar dropdown or edit
`config/settings.xlsx` and click **Reload Config** in the sidebar.

**Config is cached for 60 seconds.** Press Reload to pick up changes immediately.

---

## Monthly Workflow (UI version)

| Step | Page | Action |
|---|---|---|
| 1 | Downloads | Select sources → **Start Download** |
| 2 | Files / Promote | Review files → **Promote Now** |
| 3 | Transform / Database | **Run Full Pipeline** |
| 4 | Validation | **Run Validation** — review errors |
| 5 | Excel Reports | View generated workbooks |
| 6 | Transform / Database | **Finalize** month when approved |

---

## MisShip Ledger

The MisShip ledger lives at `data/misship_ledger.csv`.

**Business rule**: A MisShip invoice is included in revenue only when
`effective_inv_yyyymm` equals the current reporting month. The original
invoice month is always preserved and visible.

**Workflow**:
1. Navigate to **MisShip Ledger** → **Import Candidates**
2. Upload a CSV with columns: `invoice_number`, `customer`, `amount`
3. Set `original_inv_yyyymm` and `effective_inv_yyyymm`
4. Review the **View Ledger** tab to confirm entries for the current month
5. Use **Edit / Close** to defer to a later month or close resolved items

**Validation rules enforced**:
- `effective_inv_yyyymm` ≥ `original_inv_yyyymm`
- `invoice_number` cannot be blank
- No two active entries may share the same `invoice_number`
- `status` must be one of: `active`, `deferred`, `closed`

---

## Anonymization

The Anonymization page is completely separate from the production pipeline.
Output is always written to `data/anonymized_raw_temp/<YYYYMM>/` and is
never mixed with production raw files.

---

## Adding a New Pipeline Step

1. Add the CLI command to `src/run.py` (existing pattern: Click command).
2. Add a wrapper method to `src/ui/services/pipeline_runner.py`:

```python
def run_my_step(self, month: str, dry_run: bool = False) -> PipelineResult:
    if dry_run:
        return _dry_run_result("my_step")
    return _run_cli(["my_step", "--month", month], timeout=120)
```

3. Call it from the relevant page or create a new page in `src/ui/pages/`.
4. Register the new page in the `PAGES` dict in `src/ui/app.py`.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| `Config error` in sidebar | Check `config/settings.xlsx` exists and open it to verify values |
| `streamlit: command not found` | Activate venv: `.\.venv\Scripts\Activate.ps1` |
| Download fails (Playwright) | Run `playwright install chromium` inside the venv |
| Pipeline step times out | Increase `timeout` in `pipeline_runner.py` for the step |
| MisShip CSV not found | Check `data/misship_ledger.csv` — created automatically on first entry |
| Port 8501 in use | Run `python -m streamlit run src/ui/app.py --server.port 8502` |

---

## Architecture Notes

- **No business logic in the UI.** All pipeline logic stays in `src/`.
- **All heavy steps use subprocess** via `src/ui/services/pipeline_runner.py`,
  which calls the existing `src/run.py` CLI entry point.
- **Config is loaded once** per sidebar cycle using `@st.cache_data(ttl=60)`.
- **MisShip ledger** is a plain CSV — no additional database required.
- **Streamlit session state** holds: `active_config`, `environment`, `reporting_month`.
