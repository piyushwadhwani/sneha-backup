# Customer CON Report — Automation Guide

## What this report does

The Customer CON report produces an Excel workbook with one sheet ("Customer CON") containing:

- One row per EndCust that invoiced CON-classified revenue in any of the five displayed months
- Current month columns: SP Ext US$, Consol SM$, DM$, SM%, DM%, Mix, Vol, Total
- Four prior-month columns per historical period: SP Ext US$, SM%, DM%
- A Grand Total row

The report is a direct replacement for the `Customer CON` sheet in the manual SM_DM workbook. All calculations live in SQL/SQLMesh/DuckDB. Python only reads the mart output, writes the sheet, and validates the result.

---

## Source SQL marts

| Model | Purpose |
|---|---|
| `reporting_automation.mart_customer_con_monthly` | Base aggregation — one row per (inv_yyyymm, end_cust), item_group = CON |
| `reporting_automation.mart_customer_con_bridge` | Mix/Vol/Total margin bridge vs prior month |
| `reporting_automation.mart_customer_con_wide` | Report-ready wide table — one row per end_cust, current + 4 historical months as columns |
| `reporting_automation.validation_customer_con` | SQL validation model — returns only FAIL rows (empty = all pass) |

Data source: `reporting_automation.mart_sqldb` (same table as SQL DB 2026).

Filter: `item_group = 'CON'`.

Customer normalisation: `UPPER(TRIM(end_cust))` — matches Excel GETPIVOTDATA case-insensitive behaviour.

---

## Output workbook path

```
output/{YYYY}/{MM}/v{run_version}/customer_con_{YYYY}_{MM}_v{run_version}.xlsx
```

Example (April 2026, v1):
```
output/2026/04/v1/customer_con_2026_04_v1.xlsx
```

---

## How to run standalone

```bash
# Minimal (uses data/transform/2026/04/sqlmesh.db, outputs to output/2026/04/v1/)
python src/reports/generate_customer_con.py --month 2026-04

# With pipeline config (uses output path from settings)
python src/reports/generate_customer_con.py --month 2026-04 --config config/settings.yaml
```

Requires the SQLMesh plan to have been applied first so `mart_customer_con_wide` is materialized.

---

## How it runs in the monthly pipeline

The report is generated automatically as part of `run_sqlmesh_transform` in `src/run_sqlmesh.py`.

After the SQLMesh plan applies all models (including the CON marts), `_generate_customer_con_report()` is called with the live DuckDB connection. It:

1. Checks that `mart_customer_con_wide` exists in DuckDB
2. Calls `generate_customer_con(month, config, con)`
3. On success: logs the output path
4. On validation failure: adds a warning to `TransformResult.warnings` and continues — a report failure does not block the pipeline

To disable the report for a specific run, set in `config/settings.yaml`:

```yaml
reports:
  customer_con:
    enabled: false
```

---

## Validation files generated

All files are written to `data/validation/{YYYY}/{MM}/`.

| File | Content |
|---|---|
| `customer_con_pre_write_validation.csv` | Grand total tie-out (mart vs mart_sqldb source) before writing Excel. FAIL rows cause a RuntimeError. |
| `customer_con_excel_write_validation.csv` | Post-write checks: file opens, sheet exists, row count, numeric fields. |
| `customer_con_generated_vs_existing_excel_diff.csv` | Per-customer/per-field diff of generated output vs the existing SM_DM workbook found in `temp/`. Only written if a matching workbook is found. |
| `customer_con_vs_excel_diff.csv` | From standalone validation script (`scripts/validate_customer_con.py`) — not from the pipeline. |

---

## Column layout

| Excel col | Source mart column | Format |
|---|---|---|
| A | end_cust | text |
| B | current_sp_ext_usd | #,##0.00 |
| C | current_consol_sm_dollar | #,##0.00 |
| D | current_dm_dollar | #,##0.00 |
| E | current_consol_sm_pct | 0.00% |
| F | current_dm_pct | 0.00% |
| G | mix | 0.00% |
| H | vol | 0.00% |
| I | total | 0.00% |
| J | *(blank separator)* | |
| K | m1_sp_ext_usd | #,##0.00 |
| L | m1_consol_sm_pct | 0.00% |
| M | m1_dm_pct | 0.00% |
| N | *(blank separator)* | |
| O–Q | m2 block | same pattern |
| S–U | m3 block | same pattern |
| W–Y | m4 block | same pattern |

---

## Formula reference

Mix/Vol/Total formulas confirmed from the source workbook XML (see `docs/customer_con_formula_findings.md`):

```
Mix   = (current_sm_pct  − prior_sm_pct)  × current_revenue / grand_total_current_revenue
Vol   = (current_share − prior_share)     × (prior_sm_pct   − grand_total_prior_sm_pct)
Total = Mix + Vol
```

These are computed entirely in SQL (`mart_customer_con_bridge.sql`). Python writes the pre-calculated values from the mart.

---

## Known limitations and expected differences vs existing workbook

1. **Data snapshot timing**: The existing SM_DM workbook's Cust Pivot is refreshed at a point in time. If source parquet files are updated after the refresh, customers like GOOGLE, ARISTA, FLEX show differences. The automated report always uses the same snapshot as the SQL pipeline — no gap.

2. **bill_to exclusion rows**: `map_bill_to_exclude` filters certain bill_to codes in the SQL pipeline. The Excel's GETPIVOTDATA pulls from an unfiltered pivot. The ~0.5% grand total difference is from these exclusions. See `data/validation/{YYYY}/{MM}/excluded_bill_to_revenue.csv`.

3. **Customer universe**: The automated report derives the customer list dynamically from the data. The existing workbook has ~303 hardcoded rows; inactive customers with $0 current-month revenue appear blank. The automated report only includes customers with revenue in at least one of the five displayed months.

4. **Historical columns**: In the existing workbook, prior-month columns (K, L, M, etc.) contain hardcoded values pasted from the previous report. The automated report computes all historical values directly from the monthly mart data.

---

## How to troubleshoot differences vs Excel

1. Run the standalone validation script:
   ```bash
   python scripts/validate_customer_con.py --month 2026-04
   ```
   This compares `mart_sqldb` directly against the Excel sheet and writes per-customer diffs to `data/validation/2026/04/customer_con_vs_excel_diff.csv`.

2. Check `data/validation/2026/04/customer_con_pre_write_validation.csv` for any grand total mismatches between `mart_customer_con_wide` and `mart_sqldb`.

3. Check `data/validation/2026/04/customer_con_generated_vs_existing_excel_diff.csv` for per-customer field-level diffs between the generated workbook and the existing Excel.

4. For unexplained differences, check bill_to exclusions:
   ```bash
   cat data/validation/2026/04/excluded_bill_to_revenue.csv
   ```

5. For Mix/Vol discrepancies, the formulas are confirmed in `docs/customer_con_formula_findings.md`. The SQL implementation mirrors the Excel formulas exactly.
