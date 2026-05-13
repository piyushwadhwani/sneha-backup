# SQL DB Item-Cost Calculation

## Overview

The five cost/margin columns in `mart_sqldb` — **DM$**, **DL**, **Burden**, **Landing**, and **Consol SM$** — are calculated from QAD-extracted item-level cost data, not from the manual `item_cost_lookup.xlsx`.

---

## Source Files

Item-cost data is extracted from QAD for four domains and placed in the monthly raw folder:

| Source key       | File                     | Domain   |
|-----------------|--------------------------|----------|
| HSIOCHN_ITEMCOST | HSIOCHN_ITEMCOST.xlsx   | HSIOCHN  |
| HSIOCFC_ITEMCOST | HSIOCFC_ITEMCOST.xlsx   | HSIOCFC  |
| HSIOIN_ITEMCOST  | HSIOIN_ITEMCOST.xlsx    | HSIOIN   |
| HSIOVTNM_ITEMCOST| HSIOVTNM_ITEMCOST.xlsx  | HSIOVTNM |

---

## Prepared Parquet

`prepare_data.py` merges all ITEMCOST sources into a single file:

```
data/prepared/YYYY/MM/item_cost.parquet
```

Each row is stamped with `source_key`, `source_file`, and `source_domain` so the originating domain can always be recovered. If no ITEMCOST sources are configured, an empty placeholder is written so SQLMesh can still compile.

---

## FX Rate Lookup

Item-cost values in QAD are stored in local currency. A static mapping converts them to USD:

**File:** `data/mappings/map_item_cost_fx_rates.csv`

| domain   | item_cost_fx_rate | currency_note                        |
|----------|-------------------|--------------------------------------|
| HSIOVTNM | 1.0               | Item-cost currency is already USD    |
| HSIOCHN  | 0.15              | China/CFC item-cost conversion to USD|
| HSIOCFC  | 0.15              | China/CFC item-cost conversion to USD|
| HSIOIN   | 0.010             | India item-cost conversion to USD    |
| DEFAULT  | 1.0               | Default fallback rate                |

HSIOVTNM uses 1.0 because its QAD cost set is already denominated in USD.

`prepare_data.py` reads this CSV with Polars and writes `map_item_cost_fx_rates.parquet` to the same prepared-data directory. If the CSV is missing, built-in defaults are used so the pipeline does not fail.

**SQLMesh model:** `reporting_automation.map_item_cost_fx_rates`

---

## Staging Model: `stg_item_cost`

**Path:** `src/sqlmesh_project/models/staging/stg_item_cost.sql`

Reads `item_cost.parquet`, joins FX rates, and computes USD unit costs.

### Unit cost formulas

```
dm_usd_unit      = (material_tl + material_ll) * item_cost_fx_rate
dl_usd_unit      = (labor_tl    + labor_ll)    * item_cost_fx_rate
burden_usd_unit  = (burden_tl   + burden_ll
                  + overhead_tl + overhead_ll)  * item_cost_fx_rate
landing_usd_unit = (subcontract_tl + subcontract_ll) * item_cost_fx_rate
cost_total_usd_unit = cost_total * item_cost_fx_rate
```

### Join keys

| Key        | Normalized as              |
|-----------|----------------------------|
| domain    | `UPPER(TRIM(source_domain or inferred))` |
| site      | `UPPER(TRIM(site))`        |
| item_number | `UPPER(TRIM(item))`      |

### Deduplication

Natural key: `(domain, site, item_number)`

Ranking priority:
1. `cost_set = 'Standard'` preferred
2. `cost_set_type = 'GL'` preferred
3. Latest `cost_update` date
4. `source_key` as stable tie-breaker

Two rank columns are produced:
- `item_cost_rank` — rank within `(domain, site, item_number)` for exact matching
- `item_cost_domain_rank` — rank within `(domain, item_number)` for fallback matching

### FX rate status

- `KNOWN_DOMAIN_FX` — domain-specific row matched in `map_item_cost_fx_rates`
- `DEFAULT_FX_RATE` — no domain match; DEFAULT row used

---

## Mart Model: `mart_sqldb`

**Path:** `src/sqlmesh_project/models/marts/mart_sqldb.sql`

### Join strategy

The mart performs two LEFT JOINs against `stg_item_cost` to avoid duplicating revenue rows:

1. **Exact match** — `domain + site + item_number` (uses `item_cost_rank = 1`)
2. **Fallback match** — `domain + item_number` (uses `item_cost_domain_rank = 1`)

`COALESCE(exact_value, fallback_value)` selects the best available unit cost.

### Row-level cost formulas

```
dm_usd    = qty_invoiced * dm_usd_unit
dl        = qty_invoiced * dl_usd_unit
burden    = qty_invoiced * burden_usd_unit
landing   = qty_invoiced * landing_usd_unit
consol_cost = dm_usd + dl + burden + landing
consol_sm_usd = ext_inv_val - consol_cost
```

### Match status audit column

| Value                        | Meaning                                      |
|-----------------------------|----------------------------------------------|
| `MATCHED_DOMAIN_SITE_ITEM`  | Exact match on domain + site + item          |
| `MATCHED_DOMAIN_ITEM_FALLBACK` | Fallback match on domain + item only      |
| `UNMAPPED_ITEM_COST`        | No match; all cost columns default to 0      |

---

## Why `item_cost_lookup.xlsx` is not used for these columns

The legacy `item_cost_lookup.xlsx` / `map_item_cost` model contains manually maintained USD unit costs keyed by warehouse code and item number. It remains in the pipeline for the `tor_total` column only.

The five cost/margin columns now use the QAD-extracted item-cost Parquet (`stg_item_cost`) because:
- It contains the actual cost-set breakdown (material, labor, burden, overhead, subcontract) needed for the correct formula
- It applies domain-specific FX rates from a configurable lookup rather than relying on pre-converted USD values
- It is sourced directly from QAD rather than maintained manually

---

## Audit columns exposed in `mart_sqldb`

| Column                    | Description                                    |
|--------------------------|------------------------------------------------|
| `item_cost_match_status`  | Match tier (exact / fallback / unmapped)       |
| `country_mapping_status`  | MAPPED / UNMAPPED for ship-to country          |
| `oem_mapping_status`      | MAPPED / FALLBACK for OEM RE                   |
| `item_cost_fx_rate`       | FX rate used for this row's cost conversion    |
| `item_cost_fx_rate_status`| KNOWN_DOMAIN_FX or DEFAULT_FX_RATE             |
| `item_cost_total_usd_unit`| Total unit cost in USD (from stg_item_cost)    |
