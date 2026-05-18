# End-to-End Transformation Walkthrough

> Audience: non-technical reviewer who needs to follow what happens to a single
> month of data, from the raw Excel files on disk all the way to the final
> reporting tables. No code knowledge required.
>
> Read top-to-bottom once. Then use the per-step tables to point at the file
> that owns each piece of logic when you are debugging.

---

## 1. Big picture

For each reporting period (e.g. `2026-04`) the pipeline runs in **three layers**:

```
┌──────────────────────────────────────────────────────────────────────────┐
│ LAYER A — Python (src/prepare_data.py, src/run_sqlmesh.py)               │
│   Reads Excel + CSV files, snake_cases columns, stamps `report_period`,  │
│   loads everything into temporary tables inside warehouse.duckdb.        │
└──────────────────────────────────────────────────────────────────────────┘
                                ↓
┌──────────────────────────────────────────────────────────────────────────┐
│ LAYER B — SQLMesh "staging" models (src/sqlmesh_project/models/staging/) │
│   Cleans, deduplicates, FX-converts, applies SCD-2 period filters.       │
│   Produces `stg_*` and `map_*` tables.                                   │
└──────────────────────────────────────────────────────────────────────────┘
                                ↓
┌──────────────────────────────────────────────────────────────────────────┐
│ LAYER C — SQLMesh "mart" models (src/sqlmesh_project/models/marts/)      │
│   Joins staging tables together, applies business rules                  │
│   (item-cost, OEM, country, miss-ship), writes fact_revenue,             │
│   fact_revenue_adjusted, fact_backlog, fact_gl.                          │
│   Then VIEWs (curated_*, ytd_*, mart_customer_con_*) sit on top.         │
└──────────────────────────────────────────────────────────────────────────┘
```

Everything lives in **one DuckDB file**:
[data/warehouse.duckdb](data/warehouse.duckdb).
SQLMesh keeps its own bookkeeping in a separate file
[data/sqlmesh_state.duckdb](data/sqlmesh_state.duckdb) — you can ignore it for
debugging logic.

The orchestrator that drives all of this is
[src/run_sqlmesh.py](src/run_sqlmesh.py). When you "build the database" from
the UI or run `python -m src.run_sqlmesh 2026-04`, that file is what executes.

---

## 2. Inputs — files that Python loads from disk

These are the **only** files Python reads. Everything else is derived.

### 2a. Raw QAD downloads (per period)

Location: `data/raw/YYYY/MM/` (e.g. `data/raw/2026/04/`).

| File on disk (per domain)         | What it is                  | Loaded into temp table      | Used by                                                        |
|-----------------------------------|-----------------------------|------------------------------|----------------------------------------------------------------|
| `HSIO*_revenue.xlsx`              | QAD invoice/revenue lines   | `raw_revenue`                | [stg_revenue.sql](src/sqlmesh_project/models/staging/stg_revenue.sql), validations |
| `HSIO*_order_backlog.xlsx`        | Open backlog lines          | `raw_backlog`                | [fact_backlog.sql](src/sqlmesh_project/models/marts/fact_backlog.sql)              |
| `HSIO*_trial_balance.xlsx`        | Trial balance / GL          | `raw_gl`                     | [fact_gl.sql](src/sqlmesh_project/models/marts/fact_gl.sql)                        |
| `HSIO*_itemcost.xlsx`             | Per-item local-currency cost| `raw_item_cost`              | [stg_item_cost.sql](src/sqlmesh_project/models/staging/stg_item_cost.sql)          |
| `misship.xlsx` (single file)      | Miss-ship adjustment ledger | (DataFrame, then `fact_misship_ledger`) | [fact_revenue_adjusted.sql](src/sqlmesh_project/models/marts/fact_revenue_adjusted.sql) |

The list of "HSIO\*" domains active per period is driven by the **download
sources** configured in [config/settings.xlsx](config/settings.xlsx). One row
per source file with `enabled=True` and a `report_type` (revenue / backlog /
gl / item_cost / misship).

What Python does to each raw file:
1. Open the workbook, read sheet `Sheet1` (or whatever
   `transform.excel_data_sheet` is set to).
2. **Snake-case** the column headers (`"Bill To"` → `bill_to`, etc.).
3. **Strip whitespace** from every string cell.
4. **Stamp three audit columns**: `source_key`, `source_file`, `source_domain`
   (e.g. `HSIOCHN`).
5. **Stamp `report_period`** (e.g. `'2026-04'`) on every row — this is the
   partition key downstream.
6. Concatenate all domains for the same report type into one DataFrame.

The GL files get one extra step: the trial-balance columns are remapped into
the `fact_gl` shape before going into `raw_gl`
([src/prepare_data.py](src/prepare_data.py) `_trial_balance_to_gl`).

### 2b. Mapping / lookup files

Location: `mappings/current/`. These are **editable in Excel/Git** and are the
source of truth for every business label.

The 14 files fall into two groups:

**SCD-2 mappings** (history-tracked — the SCD diff is what makes them
"period-aware"). Stored as `dim_*` tables in the warehouse.

| File on disk                                | dim_* table                  | Business keys                  | What it controls                                    | Read by SQLMesh model                                                                       |
|---------------------------------------------|------------------------------|--------------------------------|-----------------------------------------------------|---------------------------------------------------------------------------------------------|
| `item_cost_lookup.xlsx`                     | `dim_item_cost`              | warehouse_code, item_number    | Legacy DM/DL/Burden/Landing/TOR fallback values     | [map_item_cost.sql](src/sqlmesh_project/models/staging/map_item_cost.sql)                   |
| `ItemGroupMapping.xlsx`                     | `dim_item_group_mapping`     | pc, pg                         | PC → PG + Item Group classification                 | [map_item_group.sql](src/sqlmesh_project/models/staging/map_item_group.sql)                 |
| `BillToExclude.xlsx`                        | `dim_billto_exclude`         | domain, bill_to_exclude        | Bill-to codes dropped from revenue                  | [map_bill_to_exclude.sql](src/sqlmesh_project/models/staging/map_bill_to_exclude.sql)       |
| `CustTypeMapping.xlsx`                      | `dim_cust_type_mapping`      | cust_type                      | Channel labeling (OEM/DIS/ICO)                      | (used by reports)                                                                           |

The SCD-diff logic lives in [src/load.py](src/load.py) `_apply_scd_diff`. On
every load, each row in the Excel file is compared against the open
(`valid_to_period IS NULL`) row in the dim table:
- new row → INSERT with `valid_from_period = @period`
- changed attribute → close the old row (`valid_to_period = @period − 1
  month`), INSERT a new one
- row missing from Excel → close the old row (soft-delete)
- same period re-load → UPDATE in place (idempotent)

This means **every `map_*` staging model has the predicate**:
```
WHERE @period >= valid_from_period
  AND (valid_to_period IS NULL OR @period <= valid_to_period)
```
which "freezes" the mapping to the version that was in effect during that
report period.

**Non-SCD reference lookups** (registered fresh on every run from the current
Excel). Stored as `raw_*` tables.

| File on disk                                | raw_* table                  | What it controls                                                                                              | Read by SQLMesh model                                                                       |
|---------------------------------------------|------------------------------|---------------------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------|
| `customer_oem_lookup.xlsx`                  | `raw_customer_oem`           | End-customer key → OEM_RE label                                                                               | [map_customer_oem.sql](src/sqlmesh_project/models/staging/map_customer_oem.sql)             |
| `billto_customer_lookup.xlsx`               | `raw_billto_customer`        | Bill-to code → Billto Cust Name RE                                                                            | [map_billto_customer.sql](src/sqlmesh_project/models/staging/map_billto_customer.sql)       |
| `country_lookup.xlsx`                       | `raw_country`                | Ship-to country code → Country RE                                                                             | [map_country_reporting.sql](src/sqlmesh_project/models/staging/map_country_reporting.sql)   |
| `wh_reporting_lookup.xlsx`                  | `raw_wh_reporting`           | EMT_SUPPLIER2 → WH RE warehouse label                                                                         | [map_warehouse_reporting.sql](src/sqlmesh_project/models/staging/map_warehouse_reporting.sql)|
| `wh_cost_multiplier.xlsx`                   | `raw_wh_cost_mult`           | EMT_SUPPLIER2 → cost multiplier used in Consol SM$ formula (with DEFAULT row as fallback)                     | [map_cost_multiplier.sql](src/sqlmesh_project/models/staging/map_cost_multiplier.sql)       |
| `map_item_cost_fx_rates.csv`                | `raw_item_cost_fx_rates`     | Source domain → local-currency-to-USD rate for item-cost conversion (with DEFAULT fallback)                   | [map_item_cost_fx_rates.sql](src/sqlmesh_project/models/staging/map_item_cost_fx_rates.sql) |

Three other mapping files (`account_mapping.xlsx`, `customer_mapping.xlsx`,
`item_mapping.xlsx`) exist in the folder but are **not currently consumed** by
the SQLMesh pipeline — they are stubs from earlier phases.

### 2c. Config

[config/settings.xlsx](config/settings.xlsx) — single source of truth for the
list of enabled download sources, the data sheet name, FX defaults, etc. Read
by [src/config.py](src/config.py).

---

## 3. The full sequence, step-by-step

When you trigger a build for period `P` (e.g. `'2026-04'`), this is exactly
what happens:

### Step 1 — Python prepares raw data in memory

[src/prepare_data.py](src/prepare_data.py) `prepare(P, config)` →
returns a dictionary of 5 DataFrames:

```
{
  'revenue'   : (all enabled HSIO*_revenue.xlsx concatenated)
  'backlog'   : (all enabled HSIO*_order_backlog.xlsx concatenated)
  'gl'        : (all enabled HSIO*_trial_balance.xlsx, reshaped to fact_gl)
  'item_cost' : (all enabled HSIO*_itemcost.xlsx concatenated)
  'misship'   : (misship.xlsx if present, else empty)
}
```

Nothing is written to disk yet.

### Step 2 — Python opens the warehouse

[src/run_sqlmesh.py](src/run_sqlmesh.py) `run_sqlmesh_transform`:
- Calls `warehouse.init_schema()` — creates every `dim_*`, `fact_*`,
  `control_period`, `audit_run` table if they don't already exist.
- Calls `warehouse.assert_writable(P)` — refuses to proceed if
  `control_period.status` for period P is `'FINAL'`.

### Step 3 — Mapping SCD diff (if "Update mappings" is on)

For each `MappingSpec` in `_MAPPING_REGISTRY`
([src/load.py:52-84](src/load.py#L52-L84)):
- Read the corresponding Excel file from `mappings/current/`.
- Compare against open rows in the matching `dim_*` table.
- INSERT new keys, close changed/missing keys, UPDATE same-period rows.
- All four diffs happen inside one transaction.

After this step, the four `dim_*` tables reflect the mapping state as of
period P.

### Step 4 — Register raw_* tables

[src/run_sqlmesh.py:459-467](src/run_sqlmesh.py#L459-L467):
- `_stamp_report_period()` adds the `report_period = P` column to each
  DataFrame.
- `_register_table()` does `DROP TABLE IF EXISTS main.raw_X; CREATE TABLE
  main.raw_X AS SELECT * FROM <DataFrame>` for each of:
  - `raw_revenue`
  - `raw_backlog`
  - `raw_gl`
  - `raw_item_cost`
- `_register_reference_lookups()` reads each non-SCD lookup Excel into its
  `raw_*` table.
- `_register_fx_rates()` reads `map_item_cost_fx_rates.csv` (or the built-in
  defaults) into `raw_item_cost_fx_rates`.

> **Important** — these raw_* tables are **overwritten** on every load. They
> only ever hold the rows for the period currently being loaded. That's why
> validation models that need the raw rows (`validation_excluded_bill_to_revenue`,
> `validation_missing_item_group_mapping`) are restated for that one period
> only.

### Step 5 — Write the miss-ship ledger

[src/run_sqlmesh.py:469-483](src/run_sqlmesh.py#L469-L483):
- Convert `misship.xlsx` rows to the ledger schema (`invoice_number`,
  `domain`, `origin_period`, `deferred_to_period`, …).
- DELETE existing ledger rows for the current period, INSERT the new ones.

`fact_misship_ledger` is **cross-period** by design — it holds every
deferral from every load so far.

### Step 6 — Run SQLMesh (the heart of it)

The orchestrator now calls `ctx.plan()` three times:

**6a.** Restate the per-period marts for period P:
- `main.fact_revenue`
- `main.fact_backlog`
- `main.fact_gl`

For each, SQLMesh resolves the upstream lineage (their `stg_*` / `map_*`
inputs), executes the model SQL, and DELETE+INSERTs the unique-key rows.

**6b.** Restate `main.fact_revenue_adjusted` once per **affected period**.
The affected set is:
```
{ P } ∪ { every origin_period in fact_misship_ledger }
     ∪ { every deferred_to_period in fact_misship_ledger }
```
Because miss-ship can shift an invoice backward, loading April can require
re-projecting January's adjusted revenue.

**6c.** Restate the two validation marts
(`validation_excluded_bill_to_revenue`,
`validation_missing_item_group_mapping`) for period P only.

### Step 7 — Audit + control bookkeeping

[src/run_sqlmesh.py:601-689](src/run_sqlmesh.py#L601-L689):
- Count rows inserted into each fact table.
- UPSERT `control_period` with status `DRAFT` (or keep `FINAL`) plus the
  totals (`control_total_revenue` = SUM(`fact_revenue.ext_inv_val`),
  `control_total_gl` = SUM(debit − credit)).
- INSERT one `audit_run` row with `run_type='load'`, plus one
  `'adjusted_rebuild'` row per affected period (chained via
  `triggered_by_run_id`).

That ends one period load. The UI's report pages and the Validation page then
query `fact_revenue_adjusted` / `curated_*` / `report_*` directly.

---

## 4. The transformation chain (model dependency tree)

```
                    raw_revenue ───────────────┐
                                                ↓
        dim_billto_exclude → map_bill_to_exclude
                                                ↓
                                       stg_revenue
                                                ↓
   raw_item_cost ─→ stg_item_cost ───────────────┐
                                                  │
   raw_customer_oem     → map_customer_oem ──────┤
   raw_billto_customer  → map_billto_customer ───┤
   raw_country          → map_country_reporting ─┤
   raw_wh_reporting     → map_warehouse_reporting┤
   raw_wh_cost_mult     → map_cost_multiplier ───┤
   dim_item_cost        → map_item_cost ─────────┤
   raw_item_cost_fx     → map_item_cost_fx_rates  │
                                                  ↓
                                          ┌── fact_revenue
                                          │   (per-period mart)
                                          │
   fact_misship_ledger → stg_misship_ledger
                                          ↓
                                 fact_revenue_adjusted
                                 (kept rows + deferred-in rows)
                                          │
              ┌───────────────────────────┼───────────────────────────┐
              ↓                           ↓                           ↓
        curated_revenue       curated_revenue_monthly      mart_customer_con_monthly
        (CSV-named view)        (YTD window view)                    │
                                          ↓                  mart_customer_con_bridge
                                 curated_revenue_ytd         mart_customer_con_wide
                                          │
              ┌───────────────────────────┼───────────────────────────┐
              ↓                           ↓                           ↓
   ytd_revenue_by_customer     ytd_revenue_by_month       ytd_revenue_by_product
                                          │
                                          ↓
                                  report_revenue_summary, …
```

Separately:
```
raw_backlog          → fact_backlog          → report_backlog_aging
raw_gl               → fact_gl               → report_gl_summary
dim_item_group_mapping → map_item_group      → validation_missing_item_group_mapping
```

---

## 5. Per-model cheat sheet (what each SQL file does)

### Staging models

| Model                              | Source                          | Purpose                                                                                                  |
|------------------------------------|---------------------------------|----------------------------------------------------------------------------------------------------------|
| `stg_revenue`                      | `raw_revenue`                   | Type-casts every column, normalises FX (USD rows get exch=1, originals × exch → USD), drops bill-to exclusions. |
| `stg_item_cost`                    | `raw_item_cost` + `map_item_cost_fx_rates` | Joins FX rate by domain. Computes DM_local / DL_local / Burden_local (subcontract is part of DM). Multiplies by FX → USD per-unit. Applies per-domain TOR factor (CHN/CFC ×1.15, IN ÷0.90, VTNM ×1.08). Applies per-domain landing % (CHN/CFC/IN 0.41 %, VTNM 0.8 %). Computes two RANK columns so the mart can prefer (domain+site+item) and fall back to (domain+item). |
| `stg_misship_ledger`               | `fact_misship_ledger`           | UPPER+TRIM normalisation of invoice_number/domain, NULL-out blank domain. Exposes all periods.            |
| `map_item_cost_fx_rates`           | `raw_item_cost_fx_rates`        | Dedup by domain, keeps first row. Includes the DEFAULT row.                                              |
| `map_customer_oem`                 | `raw_customer_oem`              | Dedup by end_cust_key. Output columns: `end_cust_key`, `oem_re`.                                         |
| `map_billto_customer`              | `raw_billto_customer`           | Dedup by bill_to_key. Output: `bill_to_key`, `billto_cust_name_re`.                                      |
| `map_country_reporting`            | `raw_country`                   | Dedup by ship_to_country_key. Output: `ship_to_country_key`, `country_re`.                               |
| `map_warehouse_reporting`          | `raw_wh_reporting`              | Dedup by EMT_SUPPLIER2. Output: `emt_supplier2`, `wh_re`.                                                |
| `map_cost_multiplier`              | `raw_wh_cost_mult`              | Dedup by EMT_SUPPLIER2 (DEFAULT row preserved as fallback). Output: `emt_supplier2`, `multiplier`.       |
| `map_bill_to_exclude`              | `dim_billto_exclude` (SCD)      | Filtered to rows valid in `@period`. Output: `domain`, `bill_to_exclude`.                                |
| `map_item_cost`                    | `dim_item_cost` (SCD)           | Filtered to `@period`, dedup by (warehouse_code, item_number). Legacy DM/DL/Burden/Landing/TOR per unit. |
| `map_item_group`                   | `dim_item_group_mapping` (SCD)  | Filtered to `@period`. PC → PG + Item Group.                                                              |

### Mart models — per-period (concrete tables, partitioned by `report_period`)

#### `fact_revenue` — the unadjusted SQL DB 2026 mart

[src/sqlmesh_project/models/marts/fact_revenue.sql](src/sqlmesh_project/models/marts/fact_revenue.sql)

1. **base CTE** — selects from `stg_revenue` filtered to `@period`, and
   computes `*_key` columns (UPPER+TRIM) for joining.
   - **Key derived column: `item_cost_source_domain`.** Item-cost joins are
     driven off `emt_supplier2`, NOT the sales domain. Mapping:
     `ASCA/SZ → HSIOCHN`, `FOC → HSIOCFC`, `IND → HSIOIN`, `VIE/VN →
     HSIOVTNM`, else use `domain`.
2. **ic_exact / ic_fallback** — top-ranked rows from `stg_item_cost` at the
   (domain, site, item) and (domain, item) granularities.
3. **joined CTE** — `base` LEFT JOINed to:
   - `ic_exact` on (item_cost_source_domain, site_key, item_number_key)
   - `ic_fallback` on (item_cost_source_domain, item_number_key)
   - `map_item_cost` (legacy) on (emt_supplier2_key, item_number_key)
   - `map_customer_oem` on `end_cust_key`
   - `map_billto_customer` on `bill_to_key`
   - `map_country_reporting` on `ship_to_country_key`
   - `map_warehouse_reporting` on `emt_supplier2_key`
   - `map_cost_multiplier` on `emt_supplier2_key`
   - `map_cost_multiplier` again on `'DEFAULT'` (for the fallback multiplier)
4. **calc CTE** — multiplies per-unit values by `qty_invoiced`:
   - `dm_usd`, `dl`, `burden`, `landing`, `tor_total`
   - **COALESCE order:** new stg_item_cost value → legacy map_item_cost value
     → 0. Records which one matched in `item_cost_match_status`.
5. **final CTE** — Consol SM$ rule:
   - For `HSIOCHN` and `HSIOCFC`: `consol_sm_usd = ext_gm` (QAD already
     reports SM$ correctly for these domains).
   - Everything else: `consol_sm_usd = ext_inv_val − (ext_inv_val − ext_gm)
     × cost_multiplier` where the multiplier is the EMT_SUPPLIER2-specific
     one, or the DEFAULT, or `0.900408` if neither found.
6. **SELECT** — renames to the SQL DB 2026 mart column shape, computes:
   - `source` = VMI / B&B / Backlog (based on ord_type and inv vs ord_yyyymm)
   - `oem_re` = Distribution / OTHER OEM (when end_cust='Disti') or
     `map_customer_oem.oem_re` (default `'OTHER OEM'`)
   - `billto_cust_name_re` = lookup, fallback by cust_type (OEM / DIS / ICO)
   - `channel` = OEM / DIS / ICO (from cust_type)
   - `prod_series_re` = pg, with `'XFP,XFP+'` → `'XFP'`
   - Status flags: `item_cost_match_status`, `country_mapping_status`,
     `oem_mapping_status`, `item_cost_fx_rate_status`

#### `fact_backlog`

[src/sqlmesh_project/models/marts/fact_backlog.sql](src/sqlmesh_project/models/marts/fact_backlog.sql)

Type-cast pass-through of `raw_backlog` filtered to `@period`. No joins — the
backlog mart does not currently apply mappings.

#### `fact_gl`

[src/sqlmesh_project/models/marts/fact_gl.sql](src/sqlmesh_project/models/marts/fact_gl.sql)

Type-cast pass-through of `raw_gl` (already in fact_gl shape from Python) filtered
to `@period`, dropping blank account_code rows.

#### `fact_revenue_adjusted` — the miss-ship-adjusted mart

[src/sqlmesh_project/models/marts/fact_revenue_adjusted.sql](src/sqlmesh_project/models/marts/fact_revenue_adjusted.sql)

For each target period X in the restate window, this model UNIONs two row sets:

**Kept rows** — rows of `fact_revenue` where `report_period = X` that are NOT
listed in the ledger as being deferred OUT of X to some other period. These
keep `misship_flag = 0`.

**Deferred-in rows** — rows of `fact_revenue` from some origin period Y where
the ledger says `(invoice_number, domain, origin=Y, deferred_to=X)`. These
get rewritten:
- `report_period` overwritten to X
- `inv_yyyymm` overwritten to `REPLACE(X, '-', '')`
- `misship_flag = 1`
- `misship_source_period = Y` (so you can trace back)
- `original_inv_yyyymm` retains the QAD-reported invoice month

The ledger join key is `(UPPER(invoice_number), domain)`. A NULL domain in
the ledger matches every domain for that invoice number (used when invoice
numbers are globally unique across domains).

### Mart models — views (sit on top of `fact_revenue_adjusted`)

| View                              | What it is                                                                                                                                              |
|-----------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------|
| `curated_revenue`                 | Pass-through of `fact_revenue_adjusted` with the original quoted CSV column headers ("INV_YYYYMM", "Inv Date", …) — used for binary-compatible Excel/CSV exports. |
| `curated_revenue_monthly`         | `fact_revenue_adjusted` filtered to `@ytd_start..@period` (the calendar-YTD window).                                                                    |
| `curated_revenue_ytd`             | Pass-through of `curated_revenue_monthly` (kept as a separate view to preserve lineage names).                                                          |
| `mart_customer_con_monthly`       | One row per (inv_yyyymm, end_cust) for Item Group = `'CON'`, summing `ext_inv_val`, `consol_sm_usd`, `dm_usd` and computing SM% / DM%.                  |
| `mart_customer_con_bridge`        | Mix / Vol / Total margin bridge comparing current month vs prior month (Excel-style IFERROR replicated via LEFT JOIN + NULL fallback).                  |
| `mart_customer_con_wide`          | Wide table for the Customer CON report — current + 4 prior months side-by-side per end_cust.                                                            |
| `ytd_revenue_by_customer`         | YTD totals grouped by end_cust × OEM_RE × billto × channel.                                                                                             |
| `ytd_revenue_by_month`            | Monthly revenue rollup within the YTD window.                                                                                                           |
| `ytd_revenue_by_product`          | YTD rollup grouped by product attributes.                                                                                                               |

### Validation marts (per-period)

| Model                                    | What it surfaces                                                                                                                       |
|------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------|
| `validation_excluded_bill_to_revenue`    | Revenue rows that **were dropped** because the bill_to matched an entry in `map_bill_to_exclude`. Audit trail of the exclusion filter. |
| `validation_missing_item_group_mapping`  | HSIOCFC/HSIOCHN/HSIOCAN revenue rows whose `item_group` value is not present in `ItemGroupMapping.xlsx`. Tells you which PC codes to add. |

### Report marts

| Model                            | Source                       | Purpose                                                            |
|----------------------------------|------------------------------|--------------------------------------------------------------------|
| `report_revenue_summary`         | `fact_revenue_adjusted`      | Revenue / margin grouped by (report_period, end_cust, oem_re, channel). |
| `report_customer_contribution`   | `fact_revenue_adjusted`      | Customer share of revenue.                                          |
| `report_revenue_by_oem`          | `fact_revenue_adjusted`      | Revenue by OEM_RE.                                                 |
| `report_backlog_aging`           | `fact_backlog`               | Aged backlog buckets.                                              |
| `report_gl_summary`              | `fact_gl`                    | GL trial-balance summary.                                          |
| `report_misship_analysis`        | `fact_revenue_adjusted`      | Shows the misship-flagged rows + their source period.              |
| `report_customer_con_monthly`    | `mart_customer_con_*`        | Excel-ready Customer CON sheet.                                    |
| `report_fact_revenue_adjusted`   | `fact_revenue_adjusted`      | Raw adjusted-revenue export.                                       |

---

## 6. Glossary of warehouse tables

| Table                              | Type          | Partition key  | What lives in it                                                                                              |
|------------------------------------|---------------|----------------|---------------------------------------------------------------------------------------------------------------|
| `raw_revenue`                      | temp (overwritten per load) | report_period | All enabled HSIO*_revenue.xlsx concatenated, snake_cased, stamped with report_period. Only the current load. |
| `raw_backlog`, `raw_gl`, `raw_item_cost` | temp                | report_period | Same shape — current period only.                                                                            |
| `raw_customer_oem`, `raw_billto_customer`, `raw_country`, `raw_wh_reporting`, `raw_wh_cost_mult`, `raw_item_cost_fx_rates` | temp | n/a | Reference lookups, overwritten on every load from the latest Excel/CSV in `mappings/current/`. |
| `dim_item_cost`, `dim_item_group_mapping`, `dim_billto_exclude`, `dim_cust_type_mapping` | persistent (SCD-2) | `valid_from_period`, `valid_to_period` | History-tracked mappings. One row per (business_key, version). |
| `fact_revenue`                     | persistent, all periods | report_period | The unadjusted SQL-DB-2026 mart. Frozen per period after a successful load. |
| `fact_revenue_adjusted`            | persistent, all periods | report_period | The miss-ship-applied mart. Rebuilt for every affected period when the ledger changes. |
| `fact_backlog`, `fact_gl`          | persistent, all periods | report_period | Mart-shaped backlog and GL.                                                                                  |
| `fact_misship_ledger`              | persistent, cross-period | n/a (uses origin_period + deferred_to_period) | Every deferral logged so far. Source of truth for who moves where. |
| `control_period`                   | persistent    | report_period (PK) | One row per period with status (EMPTY/DRAFT/FINAL), control totals, last_load_run_id.                       |
| `audit_run`                        | persistent    | run_id (PK)    | One row per pipeline action (load / adjusted_rebuild / finalize / unfinalize), with SHA-256 of input files.   |

---

## 7. Debugging cookbook

### "A revenue row went missing"

Check, in order:
1. **Was the source file present and enabled?** Settings.xlsx → download
   sources for the period.
2. **Did `raw_revenue` receive the row?**
   `SELECT COUNT(*) FROM raw_revenue WHERE invoice_number = '...'` — only
   reflects the most-recent load.
3. **Was it dropped by the bill-to exclusion?**
   Look at `validation_excluded_bill_to_revenue` for that period — if the
   row appears here, the `BillToExclude.xlsx` entry is the cause.
4. **Did it survive `stg_revenue`?**
   `SELECT * FROM stg_revenue WHERE invoice_number = '...'`.
5. **Did it survive `fact_revenue`?**
   `SELECT * FROM fact_revenue WHERE report_period = '2026-04' AND
   invoice_number = '...'`.
6. **Did miss-ship defer it to another period?**
   `SELECT * FROM fact_misship_ledger WHERE invoice_number = '...'`. If
   `deferred_to_period <> '2026-04'`, the row was moved out by design.

### "DM$ / DL / Burden / Landing / TOR is zero"

The mart applies them in this order:
1. New value from `stg_item_cost` matched on
   (item_cost_source_domain, site, item).
2. Fallback from `stg_item_cost` matched on (item_cost_source_domain, item).
3. Legacy value from `map_item_cost` on (emt_supplier2_key, item_number).
4. `0.0`.

Look at `item_cost_match_status` in `fact_revenue` — if it is
`UNMAPPED_ITEM_COST`, none of the three sources matched. Most often this is
because:
- `item_cost_lookup.xlsx` has no row for that warehouse + item, AND
- `raw_item_cost` from QAD has no row for that (domain, site, item).

Also confirm that the **item-cost source domain** computed from
`emt_supplier2` is what you expect (ASCA/SZ → HSIOCHN, FOC → HSIOCFC,
IND → HSIOIN, VIE/VN → HSIOVTNM, else use `domain`). FOC sales rows have
`domain='HSIOCAN'` but should pull HSIOCFC item costs — this is intentional.

### "Consol SM$ looks wrong"

For HSIOCHN / HSIOCFC: `Consol SM$ = EXT GM` (taken directly from QAD).
Everything else uses the cost multiplier. Check
[fact_revenue.sql lines 178-184](src/sqlmesh_project/models/marts/fact_revenue.sql#L178-L184).

The multiplier comes from `wh_cost_multiplier.xlsx`. Look up the warehouse
(`emt_supplier2`) in that sheet. If absent, the DEFAULT row applies. If even
DEFAULT is missing, the hard-coded fallback `0.900408` is used.

### "OEM_RE / Billto Cust Name RE / Country RE / WH RE is wrong"

These come from the four non-SCD lookup files in `mappings/current/`. They
are read fresh on every load, so editing the Excel + re-loading the period
is enough to update them.

### "Item Group is wrong / unmapped"

`item_group` in `fact_revenue` is the **raw QAD value**, not the mapped
one. The mapped value lives in `dim_item_group_mapping` (SCD-2). To see
which raw item_group codes are unmapped, query
`validation_missing_item_group_mapping` for the period.

### "FX rate looks wrong for item cost"

`stg_item_cost.item_cost_fx_rate_status` tells you whether the rate came
from a known domain row (`KNOWN_DOMAIN_FX`) or the DEFAULT fallback
(`DEFAULT_FX_RATE`). The values are read from
`mappings/current/map_item_cost_fx_rates.csv` — see
[map_item_cost_fx_rates.sql](src/sqlmesh_project/models/staging/map_item_cost_fx_rates.sql).

Built-in defaults (used when the CSV is missing):
- `HSIOVTNM` = 1.0 (already USD)
- `HSIOCHN` = 0.1412
- `HSIOCFC` = 0.1412
- `HSIOIN` = 0.0119
- `DEFAULT` = 1.0

### "Revenue numbers shifted after a re-load of an older period"

Loading an old period re-runs `fact_revenue_adjusted` for every affected
period (because the SCD-2 mappings or the miss-ship ledger may have
changed). Check `audit_run` — there will be one `'load'` row plus one
`'adjusted_rebuild'` row per affected period. Compare
`control_period.control_total_revenue` before vs after.

---

## 8. File-to-purpose quick reference

| File                                                                                          | Role                                                       |
|-----------------------------------------------------------------------------------------------|------------------------------------------------------------|
| [src/prepare_data.py](src/prepare_data.py)                                                    | Reads raw Excel into in-memory DataFrames.                 |
| [src/run_sqlmesh.py](src/run_sqlmesh.py)                                                      | The orchestrator. Registers temp tables, runs SQLMesh, writes audit/control rows. |
| [src/load.py](src/load.py)                                                                    | Mapping registry (`_MAPPING_REGISTRY`) + SCD diff logic.   |
| [src/warehouse.py](src/warehouse.py)                                                          | DuckDB connection, schema DDL, period write-guard.         |
| [src/config.py](src/config.py)                                                                | Reads `config/settings.xlsx` into `PipelineConfig`.        |
| [src/sqlmesh_project/models/staging/](src/sqlmesh_project/models/staging/)                    | All `stg_*` and `map_*` model SQL.                         |
| [src/sqlmesh_project/models/marts/](src/sqlmesh_project/models/marts/)                        | All `fact_*`, `curated_*`, `ytd_*`, `mart_customer_con_*` SQL. |
| [src/sqlmesh_project/models/validation/](src/sqlmesh_project/models/validation/)              | Two validation models surfaced on the Validation page.     |
| [src/sqlmesh_project/models/reports/](src/sqlmesh_project/models/reports/)                    | Report views consumed by the Reports UI page.              |
| [mappings/current/](mappings/current/)                                                        | All editable lookup / SCD source files.                    |
| [config/settings.xlsx](config/settings.xlsx)                                                  | Which sources are enabled per period, default FX, etc.     |
| [data/warehouse.duckdb](data/warehouse.duckdb)                                                | The actual database — open with DuckDB CLI to inspect.     |
