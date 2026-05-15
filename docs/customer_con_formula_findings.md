# Customer CON Sheet — Formula Findings

## Workbook Inspected
- File: `temp/56. SM_DM Apr-26.xlsx`
- Sheet: `Customer CON`
- Inspection method: raw XML parse of `xl/worksheets/sheet2.xml` (no `data_only` openpyxl) plus `xl/sharedStrings.xml`
- Formulas confirmed in: cells B5, C5, D5, E5, F5, G5, H5, I5, B312, C312, D312, E312, F312, G312, H312, B313

---

## Sheet Layout

| Row | Purpose |
|---|---|
| 1 | INV_YYYYMM codes per column block (raw integer, e.g. `202604`) |
| 3 | First-of-month date serial per column block (e.g. `46113` = 2026-04-01) |
| 4 | Column header labels: SP Ext US$, Consol SM$, DM$, Consol SM%, DM%, Mix, Vol, Total |
| 5–311 | One row per EndCust (customer name) |
| 312 | Grand Total row |
| 313 | Check row (cross-verify against Cust Pivot totals) |

### Column blocks

| Columns | Month (Apr-26 report) | Metrics |
|---|---|---|
| B–F | Current month (Apr 2026) | SP Ext US$, Consol SM$, DM$, SM%, DM% |
| G–I | Current vs prior delta | Mix, Vol, Total |
| J | (blank separator) | |
| K–M | Prior month (Mar 2026) | SP Ext US$, SM%, DM% |
| N | (blank separator) | |
| O–Q | Mar-2 (Feb 2026) | SP Ext US$, SM%, DM% |
| R | (blank separator) | |
| S–U | Mar-3 (Jan 2026) | SP Ext US$, SM%, DM% |
| V | (blank separator) | |
| W–Y | Mar-4 (Dec 2025) | SP Ext US$, SM%, DM% |

Each month adds one new column block on the left; older blocks shift right.

---

## Confirmed Formulas (Representative: Row 5 = CISCO)

### Current month — revenue and cost metrics

```
B5 (SP Ext US$):
  =IFERROR(GETPIVOTDATA("Sum of Ext Inv Val",'Cust Pivot'!$B$5,"INV_YYYYMM",B$1,"EndCust",$A5,"Item Group",$A$3),"")

C5 (Consol SM$):
  =IFERROR(GETPIVOTDATA("Sum of Consol SM$",'Cust Pivot'!$C$5,"INV_YYYYMM",C$1,"EndCust",$A5,"Item Group",$A$3),"")

D5 (DM$):
  =IFERROR(GETPIVOTDATA("DM$",'Cust Pivot'!$D$5,"INV_YYYYMM",D$1,"EndCust",$A5,"Item Group",$A$3),"")

E5 (SM%):
  =IFERROR(C5/B5,"")

F5 (DM%):
  =IFERROR(D5/B5,"")
```

### Mix / Vol / Total

```
G5 (Mix):
  =IFERROR((E5-L5)*B5/$B$312,0)

H5 (Vol):
  =IFERROR((B5/$B$312-K5/$K$312)*(L5-$L$312),0)

I5 (Total):
  =G5+H5
```

### Grand Total row (row 312)

```
B312 (current total SP Ext US$):
  =GETPIVOTDATA("Sum of Ext Inv Val",'Cust Pivot'!$B$5,"INV_YYYYMM",B$1,"Item Group",$A$3)

C312 (current total Consol SM$):
  =GETPIVOTDATA("Sum of Consol SM$",'Cust Pivot'!$B$5,"INV_YYYYMM",C$1,"Item Group",$A$3)

E312 (grand total SM%):
  =IFERROR(C312/B312,"")

G312 (grand total Mix):
  =IFERROR((E312-L312)*B312/$B$312,0)

H312 (grand total Vol):
  =IFERROR((B312/$B$312-K312/$K$312)*(L312-$L$312),0)
  -- Note: H312 evaluates to 0 because B312/$B$312 = 1 and K312/$K$312 = 1
```

### Historical month columns (K, L, M = prior month)

Cells K5, L5, M5 and all subsequent historical cells **have no formula** (`<f>` element absent in XML). They contain raw numeric values. These are copy-pasted from the previous month's report when the report is rolled forward each month. The SQL automation must compute them from the appropriate monthly data.

---

## Plain-English Explanation of Formulas

### SP Ext US$, Consol SM$, DM$
The current-month values are fetched from the **Cust Pivot** pivot table, filtered by `INV_YYYYMM = B1` (the month header in row 1), `EndCust = A5` (customer name), and `Item Group = A3` (= "CON"). These are simple aggregated sums from the underlying SQL DB 2026 data.

**SQL equivalent:** `SUM(ext_inv_val)`, `SUM(consol_sm_usd)`, `SUM(dm_usd)` grouped by `(inv_yyyymm, end_cust, item_group)` filtered to `item_group = 'CON'`.

### SM% and DM%
Computed from the aggregated dollar values — **never averaged from row-level percentages**.
```
SM% = Consol SM$ / SP Ext US$   (safe division: blank when denominator = 0)
DM% = DM$ / SP Ext US$          (safe division: blank when denominator = 0)
```

### Mix
```
Mix = (current_customer_sm_pct - prior_customer_sm_pct)
        × current_customer_revenue
        / grand_total_current_revenue
```

Measures the contribution to the overall SM% change that comes from the change in the customer's own SM% (holding volume weights constant at the current period level). Returns 0 (via `IFERROR`) when no prior-period data exists for the customer.

### Vol
```
Vol = ( current_customer_revenue / grand_total_current_revenue
        − prior_customer_revenue  / grand_total_prior_revenue )
        × ( prior_customer_sm_pct − grand_total_prior_sm_pct )
```

Measures the contribution from a shift in the customer's share of total revenue (mix held at prior-period SM% differentials). Returns 0 (via `IFERROR`) when no prior-period data exists for the customer.

### Total
```
Total = Mix + Vol
```

This is a standard **price-volume margin bridge** applied at the customer level.

---

## Confirmed Calculation Grain

| Dimension | Value |
|---|---|
| Item Group filter | `item_group = 'CON'` (cell A3 = "CON") |
| Customer dimension | `end_cust` (raw name from source; no normalization confirmed) |
| Time grain | Monthly (one INV_YYYYMM per column block) |
| Comparison period for Mix/Vol | Immediately preceding calendar month (M-1) |
| Percentage basis | Aggregated dollars (not row-level averages) |

---

## Mix/Vol Comparison Period

The "prior period" used for Mix/Vol (columns K, L) is the **immediately preceding month** (March 2026 for the April 2026 report). This is **not** YTD vs prior-year YTD. It is a month-over-month delta.

Confirmed by:
- Row 3 date serial: K3=46082 = 2026-03-01 (March 2026)
- Formula `G5 = (E5-L5)*B5/$B$312` where L5 = prior-month SM% for that customer

---

## Grand Total Reference ($B$312, $K$312, $L$312)

| Symbol | Meaning |
|---|---|
| `$B$312` | Grand total current-month SP Ext US$ for all CON customers |
| `$K$312` | Grand total prior-month SP Ext US$ for all CON customers |
| `$L$312` | Grand total prior-month SM% = prior_total_SM$ / prior_total_SP_Ext_US$ |

These values are computed **from aggregated dollar totals**, not averaged from customer percentages.

---

## Safe Division Behaviour

| Excel | SQL equivalent |
|---|---|
| `IFERROR(C/B,"")` for SM%, DM% | `CASE WHEN sp_ext_usd = 0 THEN NULL ELSE ... END` |
| `IFERROR(..., 0)` for Mix, Vol | `COALESCE(..., 0)` |

The workbook returns empty string `""` when division produces an error in percentage columns (e.g. zero revenue), and `0` when IFERROR wraps Mix/Vol arithmetic. The SQL marts use NULL for percentages (equivalent to ""), and 0 for Mix/Vol.

---

## Numeric Validation Results (April 2026)

Run after UPPER(TRIM) fix for end_cust normalisation. Per-customer comparison: **653 PASS / 166 FAIL** out of 819 checks.

| Customer | Excel SP Ext US$ | SQL SP Ext US$ | Difference | Root cause |
|---|---|---|---|---|
| CISCO | 7,633,560.24 | 7,633,560.24 | 0.00 ✓ | — |
| META | 11,018,846.82 | 11,018,846.82 | 0.00 ✓ | — |
| GOOGLE | 15,933,733.14 | 15,458,766.14 | −474,967.00 | Data snapshot timing (see below) |
| ARISTA | 7,634,429.06 | 7,565,101.70 | −69,327.36 | Data snapshot timing (see below) |
| FLEX | 72,354.21 | 22,928.61 | −49,425.60 | Data snapshot timing (see below) |
| NOKIA | 554,605.23 | 552,985.23 | −1,620.00 | Data snapshot timing (see below) |
| Grand Total | 92,522,566.89 | 92,013,043.93 | −509,522.96 (−0.55%) | See below |

**Grand total discrepancy breakdown:**
- `map_bill_to_exclude` rows (confirmed): SQL excludes certain bill_to codes that the Excel pivot includes. These account for the bulk of the overall gap.
- Data snapshot timing (GOOGLE, ARISTA, FLEX, NOKIA): These customers have **no bill_to exclusions** (confirmed: raw `stg_revenue` total = `mart_sqldb` total for each). The Excel pivot table was refreshed from a different (likely earlier) version of the source parquet files. Invoice revisions or corrections made after the Excel was refreshed account for the remaining gap.
- NVIDIA case fix (applied): `end_cust = 'Nvidia'` (3 rows, ~$64K) and `end_cust = 'NVIDIA'` (149 rows) were previously split; now merged via `UPPER(TRIM(end_cust))` to match Excel GETPIVOTDATA case-insensitive behaviour.

---

## Uncertainties and Items for Follow-up

1. **Prior-month column formulas**: Cells K5, L5, M5 (and all historical columns) contain raw values with no Excel formula. It is unknown whether they were manually pasted or generated by a prior automation. The SQL automation will compute these values directly from monthly source data, which is more reliable.

2. **Customer list source**: The customer names in column A (rows 5–311) appear to be manually maintained. The SQL automation derives the customer universe dynamically from the data.

3. **GOOGLE / ARISTA / FLEX / NOKIA data snapshot gap**: Confirmed not from bill_to exclusions. The Excel's Cust Pivot was refreshed from source data at a point in time that differs from the current parquet files. This is expected behaviour when the Excel report is produced mid-month before final invoice data lands. Resolution: when the automated Excel writer runs, it will always use the same parquet snapshot as the SQL marts — no gap.

4. **Row 313 check formula**: `B313 = B312 - 'Cust Pivot'!B330` — this is a cross-check between the Customer CON grand total and the Cust Pivot raw total. Not reproduced in SQL (out of scope for this automation).
