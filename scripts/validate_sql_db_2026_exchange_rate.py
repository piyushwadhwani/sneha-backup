"""
Validate the SQL DB 2026 exchange-rate + item-cost rules against the warehouse.

Runs entirely locally -- no network. Compares against the user's golden
SQL DB 2026 workbook (which we cannot upload), then cross-checks the
warehouse DuckDB (fact_revenue, fact_revenue_adjusted, map_item_cost_fx_rates,
stg_item_cost) to confirm the same rules are applied by the pipeline.

Usage
-----
  python scripts/validate_sql_db_2026_exchange_rate.py \
      --workbook  "path/to/56. SM_DM Apr-26.xlsx" \
      --duckdb    data/warehouse.duckdb \
      --period    2026-04 \
      [--tolerance 0.02] \
      [--sample 5] \
      [--out-dir  data/validation]

Exit codes
----------
  0 -- every rule PASSed
  1 -- at least one rule FAILed; per-rule failing rows written to --out-dir
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import polars as pl


# ---------------------------------------------------------------------------
# Expected golden values from the SQL DB 2026 workbook
# ---------------------------------------------------------------------------

EXPECTED_ITEM_COST_FX = {
    "HSIOCHN":  0.1412,
    "HSIOCFC":  0.1412,
    "HSIOIN":   0.0119,
    "HSIOVTNM": 1.0,
}

# emt_supplier2 -> item-cost source domain.  FOC must NOT pick HSIOCHN cost.
EXPECTED_SOURCE_MAP = {
    "ASCA": "HSIOCHN",
    "SZ":   "HSIOCHN",
    "FOC":  "HSIOCFC",
    "IND":  "HSIOIN",
    "VIE":  "HSIOVTNM",
    "VN":   "HSIOVTNM",
}

# Known QAD invoice exchange rates from the workbook (informational only --
# the script asserts the multiplicative relationship, not the magnitudes).
KNOWN_QAD_INVOICE_FX_RMB = {
    202601: 0.14350,
    202602: 0.14477,
    202603: 0.14499,
    202604: 0.14627,
}


# ---------------------------------------------------------------------------
# Result container
# ---------------------------------------------------------------------------

@dataclass
class RuleResult:
    rule_id: str
    title: str
    passed: bool
    checked: int = 0
    failed: int = 0
    max_abs_diff: float | None = None
    sample: pl.DataFrame | None = None
    note: str = ""
    out_path: Path | None = None

    def summary_line(self) -> str:
        status = "PASS" if self.passed else "FAIL"
        bits = [f"[{status}] {self.rule_id} {self.title}"]
        if self.checked:
            bits.append(f"checked={self.checked}")
        if self.failed:
            bits.append(f"failed={self.failed}")
        if self.max_abs_diff is not None:
            bits.append(f"max_abs_diff={self.max_abs_diff:.6g}")
        if self.note:
            bits.append(self.note)
        return " | ".join(bits)


# ---------------------------------------------------------------------------
# Workbook helpers
# ---------------------------------------------------------------------------

_WB_INVOICE_SHEETS = (
    "SQL DB 2026", "SQL_DB_2026", "Curated", "Revenue", "Sheet1",
)


def _read_workbook_revenue(workbook: Path) -> pl.DataFrame:
    """Pick the first sheet that looks like the SQL DB 2026 curated table."""
    last_err: Exception | None = None
    for sheet in _WB_INVOICE_SHEETS:
        try:
            df = pl.read_excel(workbook, sheet_name=sheet)
        except Exception as exc:
            last_err = exc
            continue
        if df.is_empty():
            continue
        if any(c in df.columns for c in
               ("Ext Inv Val", "ext_inv_val", "EXT INV VAL")):
            return df
    # Fallback: first sheet
    try:
        return pl.read_excel(workbook, sheet_id=1)
    except Exception as exc:
        raise RuntimeError(
            f"Could not read workbook {workbook}: {exc}; "
            f"last sheet error: {last_err}"
        )


def _normalize_cols(df: pl.DataFrame) -> pl.DataFrame:
    rename = {}
    for c in df.columns:
        key = (
            c.lower().replace("$", "_usd")
             .replace("(", "_").replace(")", "")
             .replace(".", "").replace(" ", "_")
        )
        while "__" in key:
            key = key.replace("__", "_")
        rename[c] = key.strip("_")
    return df.rename(rename)


def _col(df: pl.DataFrame, *candidates: str) -> str | None:
    """Return the first matching normalised column name."""
    cols = set(df.columns)
    for c in candidates:
        if c in cols:
            return c
    return None


# ---------------------------------------------------------------------------
# Rule 1 -- Workbook invoice FX relationships
# ---------------------------------------------------------------------------

def rule_workbook_invoice_fx(
    wb: pl.DataFrame, tolerance: float, sample: int,
) -> list[RuleResult]:
    """Each (USD, original_currency, exch_rates) triple satisfies USD = orig * fx."""
    results: list[RuleResult] = []
    pairs = [
        ("ext_inv_val",       "ext_inv_val_originalcurrency", "1A", "Ext Inv Val = Ext Inv Val(OriginalCurrency) * Exch Rates"),
        ("so_price",          "price_originalcurrency",       "1B", "SO Price = Price(OriginalCurrency) * Exch Rates"),
        ("cost",              "std_cost_originalcurrency",    "1C", "Cost = Std Cost(OriginalCurrency) * Exch Rates"),
        ("ext_gm",            "ext_gm_originalcurrency",      "1D", "EXT GM = EXT GM(OriginalCurrency) * Exch Rates"),
    ]
    fx_col = _col(wb, "exch_rates", "exch_rate", "exchrate")
    if fx_col is None:
        results.append(RuleResult("1*", "Workbook invoice FX",
                                  passed=False, note="No exch_rates column found"))
        return results
    for usd_col, orig_col, rid, title in pairs:
        usd = _col(wb, usd_col)
        orig = _col(wb, orig_col)
        if usd is None or orig is None:
            results.append(RuleResult(rid, title,
                                      passed=False,
                                      note=f"missing cols usd={usd} orig={orig}"))
            continue
        df = wb.select([
            pl.col(usd).cast(pl.Float64, strict=False).alias("usd"),
            pl.col(orig).cast(pl.Float64, strict=False).alias("orig"),
            pl.col(fx_col).cast(pl.Float64, strict=False).alias("fx"),
        ]).drop_nulls()
        if df.is_empty():
            results.append(RuleResult(rid, title, passed=True, checked=0,
                                      note="no rows with all 3 values"))
            continue
        df = df.with_columns([
            (pl.col("orig") * pl.col("fx")).alias("expected_usd"),
            (pl.col("usd") - pl.col("orig") * pl.col("fx")).abs().alias("abs_diff"),
        ])
        bad = df.filter(pl.col("abs_diff") > tolerance)
        max_diff = float(df.select(pl.col("abs_diff").max()).item() or 0.0)
        results.append(RuleResult(
            rid, title,
            passed=bad.is_empty(),
            checked=df.height,
            failed=bad.height,
            max_abs_diff=max_diff,
            sample=bad.head(sample) if not bad.is_empty() else None,
        ))
    return results


# ---------------------------------------------------------------------------
# Rule 2 -- Workbook USD rows have exch_rates = 1
# ---------------------------------------------------------------------------

def rule_workbook_usd_fx_is_one(
    wb: pl.DataFrame, tolerance: float, sample: int,
) -> RuleResult:
    fx_col = _col(wb, "exch_rates", "exch_rate")
    cur_col = _col(wb, "currency_original", "currencyoriginal", "currency")
    if fx_col is None or cur_col is None:
        return RuleResult("2", "USD rows have Exch Rates = 1",
                          passed=False,
                          note=f"missing cols fx={fx_col} currency={cur_col}")
    df = wb.select([
        pl.col(cur_col).cast(pl.Utf8).str.strip_chars().str.to_uppercase().alias("cur"),
        pl.col(fx_col).cast(pl.Float64, strict=False).alias("fx"),
    ]).filter(pl.col("cur") == "USD").drop_nulls()
    if df.is_empty():
        return RuleResult("2", "USD rows have Exch Rates = 1", passed=True,
                          checked=0, note="no USD rows present")
    bad = df.filter((pl.col("fx") - 1.0).abs() > tolerance)
    max_diff = float(df.select((pl.col("fx") - 1.0).abs().max()).item() or 0.0)
    return RuleResult("2", "USD rows have Exch Rates = 1",
                      passed=bad.is_empty(),
                      checked=df.height, failed=bad.height,
                      max_abs_diff=max_diff,
                      sample=bad.head(sample) if not bad.is_empty() else None)


# ---------------------------------------------------------------------------
# Rule 3 -- map_item_cost_fx_rates in warehouse matches expected
# ---------------------------------------------------------------------------

def rule_warehouse_item_cost_fx(con: duckdb.DuckDBPyConnection) -> RuleResult:
    df = con.execute(
        "SELECT UPPER(TRIM(domain)) AS domain, "
        "       CAST(item_cost_fx_rate AS DOUBLE) AS fx "
        "FROM main.map_item_cost_fx_rates"
    ).pl()
    actual = {r["domain"]: r["fx"] for r in df.iter_rows(named=True)}
    failed_rows = []
    for dom, exp in EXPECTED_ITEM_COST_FX.items():
        got = actual.get(dom)
        if got is None or abs(got - exp) > 1e-6:
            failed_rows.append({"domain": dom, "expected": exp, "actual": got})
    sample = pl.DataFrame(failed_rows) if failed_rows else None
    return RuleResult(
        "3", "map_item_cost_fx_rates matches workbook FX",
        passed=not failed_rows,
        checked=len(EXPECTED_ITEM_COST_FX),
        failed=len(failed_rows),
        sample=sample,
    )


# ---------------------------------------------------------------------------
# Rule 4 -- Item-cost source mapping based on emt_supplier2 (FOC -> HSIOCFC etc.)
# ---------------------------------------------------------------------------

def rule_source_domain_mapping(
    con: duckdb.DuckDBPyConnection, period: str, sample: int,
) -> RuleResult:
    """For each row in fact_revenue for the period, recompute the expected
    item_cost_source_domain from EMT_SUPPLIER2 and check it points at a
    domain present in stg_item_cost (i.e. the join key would actually match).
    """
    df = con.execute(
        """
        SELECT
          UPPER(TRIM(emt_supplier2)) AS emt_sup2,
          UPPER(TRIM(domain))        AS sales_domain,
          UPPER(TRIM(item_number))   AS item_number,
          item_cost_match_status,
          item_cost_total_usd_unit
        FROM main.fact_revenue
        WHERE report_period = ?
        """, [period]
    ).pl()
    if df.is_empty():
        return RuleResult("4", "EMT_SUPPLIER2 -> item-cost source domain",
                          passed=False, note=f"no rows in fact_revenue for {period}")

    def expected_domain(sup: str | None, sales: str | None) -> str:
        return EXPECTED_SOURCE_MAP.get((sup or "").upper().strip(),
                                       (sales or "").upper().strip())

    df = df.with_columns(
        pl.struct(["emt_sup2", "sales_domain"]).map_elements(
            lambda r: expected_domain(r["emt_sup2"], r["sales_domain"]),
            return_dtype=pl.Utf8,
        ).alias("expected_source")
    )

    # Which (expected_source, item_number) combos are present in stg_item_cost?
    ic = con.execute(
        "SELECT UPPER(TRIM(domain)) AS d, UPPER(TRIM(item_number)) AS i "
        "FROM main.stg_item_cost WHERE item_cost_domain_rank = 1"
    ).pl()
    have = set(zip(ic["d"].to_list(), ic["i"].to_list()))

    df = df.with_columns(
        pl.struct(["expected_source", "item_number"]).map_elements(
            lambda r: (r["expected_source"], r["item_number"]) in have,
            return_dtype=pl.Boolean,
        ).alias("expected_source_has_cost")
    )

    # Sniff for the specific FOC bug: rows where EMT_SUPPLIER2='FOC' but the
    # only available cost is in HSIOCHN -- the mart would have looked there
    # under the old code.
    foc_misroute = df.filter(
        (pl.col("emt_sup2") == "FOC")
        & (pl.col("item_cost_match_status") == "UNMAPPED_ITEM_COST")
    )

    bad = df.filter(
        (pl.col("expected_source_has_cost"))
        & (pl.col("item_cost_match_status") == "UNMAPPED_ITEM_COST")
    )

    return RuleResult(
        "4", "EMT_SUPPLIER2 -> item-cost source-domain join matched",
        passed=bad.is_empty(),
        checked=df.height,
        failed=bad.height,
        note=(f"FOC unmapped rows: {foc_misroute.height}"
              if foc_misroute.height else ""),
        sample=bad.head(sample) if not bad.is_empty() else None,
    )


# ---------------------------------------------------------------------------
# Rule 5 -- Subcontract is in DM (not in Landing) in stg_item_cost
# ---------------------------------------------------------------------------

def rule_subcontract_in_dm(
    con: duckdb.DuckDBPyConnection, tolerance: float, sample: int,
) -> RuleResult:
    """For every stg_item_cost row, dm_usd_unit must equal
    (material + subcontract) * fx_rate, and landing must NOT equal
    (subcontract * fx_rate)."""
    df = con.execute(
        """
        SELECT
          domain, site, item_number,
          item_cost_fx_rate,
          material_tl_local, material_ll_local,
          subcontract_tl_local, subcontract_ll_local,
          dm_usd_unit, landing_usd_unit,
          tor_material_usd_unit, landing_pct
        FROM main.stg_item_cost
        WHERE item_cost_rank = 1
        """
    ).pl()
    if df.is_empty():
        return RuleResult("5", "Subcontract in DM, Landing from TOR Material",
                          passed=True, note="no item-cost rows")
    df = df.with_columns([
        ((pl.col("material_tl_local") + pl.col("material_ll_local")
          + pl.col("subcontract_tl_local") + pl.col("subcontract_ll_local"))
         * pl.col("item_cost_fx_rate")).alias("expected_dm"),
        ((pl.col("subcontract_tl_local") + pl.col("subcontract_ll_local"))
         * pl.col("item_cost_fx_rate")).alias("subcontract_usd"),
        (pl.col("tor_material_usd_unit") * pl.col("landing_pct"))
            .round(5).alias("expected_landing"),
    ])
    bad_dm      = df.filter((pl.col("dm_usd_unit") - pl.col("expected_dm")).abs() > tolerance)
    bad_landing = df.filter((pl.col("landing_usd_unit") - pl.col("expected_landing")).abs() > 1e-4)
    # Cross-bug sniff: landing == subcontract would mean the old code is still in.
    smells_like_old = df.filter(
        (pl.col("subcontract_usd") > 0)
        & ((pl.col("landing_usd_unit") - pl.col("subcontract_usd")).abs() < 1e-6)
    )
    failed = bad_dm.height + bad_landing.height
    notes = []
    if smells_like_old.height:
        notes.append(f"{smells_like_old.height} rows look like the OLD "
                     f"subcontract=landing code")
    return RuleResult(
        "5", "stg_item_cost: DM = material+subcontract, Landing from TOR Material",
        passed=failed == 0,
        checked=df.height,
        failed=failed,
        note="; ".join(notes),
        sample=(bad_dm.head(sample) if not bad_dm.is_empty()
                else bad_landing.head(sample) if not bad_landing.is_empty()
                else None),
    )


# ---------------------------------------------------------------------------
# Rule 6 -- fact_revenue_adjusted preserves invoice economics from fact_revenue
# ---------------------------------------------------------------------------

def rule_adjusted_preserves_economics(
    con: duckdb.DuckDBPyConnection, period: str, tolerance: float, sample: int,
) -> RuleResult:
    """For misship-shifted rows in fact_revenue_adjusted (misship_flag=1 and
    report_period = X != misship_source_period), the ext_inv_val, exch_rates,
    and computed cost columns must equal the source fact_revenue values from
    the original period.  fact_revenue_adjusted is forbidden from
    recalculating FX or cost."""
    df = con.execute(
        """
        WITH adj AS (
          SELECT *
          FROM main.fact_revenue_adjusted
          WHERE report_period = ?
            AND misship_flag = 1
        )
        SELECT
          adj.invoice_number,
          adj.misship_source_period,
          adj.ext_inv_val          AS adj_ext_inv_val,
          src.ext_inv_val          AS src_ext_inv_val,
          adj.exch_rates           AS adj_fx,
          src.exch_rates           AS src_fx,
          adj.dm_usd               AS adj_dm,
          src.dm_usd               AS src_dm,
          adj.dl                   AS adj_dl,
          src.dl                   AS src_dl,
          adj.burden               AS adj_burden,
          src.burden               AS src_burden,
          adj.landing              AS adj_landing,
          src.landing              AS src_landing,
          adj.tor_total            AS adj_tor,
          src.tor_total            AS src_tor
        FROM adj
        JOIN main.fact_revenue src
          ON UPPER(TRIM(src.invoice_number)) = UPPER(TRIM(adj.invoice_number))
         AND src.report_period = adj.misship_source_period
        """, [period]
    ).pl()
    if df.is_empty():
        return RuleResult("6", "fact_revenue_adjusted preserves invoice economics",
                          passed=True, checked=0,
                          note=f"no misship-shifted rows in {period}")
    checks = [
        ("ext_inv_val", "adj_ext_inv_val", "src_ext_inv_val"),
        ("exch_rates",  "adj_fx",          "src_fx"),
        ("dm_usd",      "adj_dm",          "src_dm"),
        ("dl",          "adj_dl",          "src_dl"),
        ("burden",      "adj_burden",      "src_burden"),
        ("landing",     "adj_landing",     "src_landing"),
        ("tor_total",   "adj_tor",         "src_tor"),
    ]
    expr = [
        ((pl.col(a).fill_null(0.0) - pl.col(b).fill_null(0.0)).abs())
            .alias(f"diff_{label}")
        for label, a, b in checks
    ]
    df = df.with_columns(expr)
    diff_cols = [f"diff_{label}" for label, _, _ in checks]
    df = df.with_columns(pl.max_horizontal(diff_cols).alias("max_diff"))
    bad = df.filter(pl.col("max_diff") > tolerance)
    max_diff = float(df.select(pl.col("max_diff").max()).item() or 0.0)
    return RuleResult(
        "6", "fact_revenue_adjusted preserves invoice economics",
        passed=bad.is_empty(),
        checked=df.height, failed=bad.height,
        max_abs_diff=max_diff,
        sample=bad.head(sample) if not bad.is_empty() else None,
    )


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workbook", type=Path, required=False,
                    help="Path to the SQL DB 2026 xlsx (workbook FX rules).")
    ap.add_argument("--duckdb",   type=Path, required=True,
                    help="Path to data/warehouse.duckdb")
    ap.add_argument("--period",   type=str, required=True,
                    help="report_period to validate (YYYY-MM)")
    ap.add_argument("--tolerance", type=float, default=0.02,
                    help="USD-equality tolerance for diffs (default 0.02)")
    ap.add_argument("--sample",   type=int, default=5,
                    help="Sample rows per failing rule (default 5)")
    ap.add_argument("--out-dir",  type=Path,
                    default=Path("data/validation"))
    args = ap.parse_args(argv)

    results: list[RuleResult] = []

    # ---- Workbook rules (1, 2) ----
    if args.workbook is not None:
        if not args.workbook.exists():
            print(f"ERROR: workbook not found at {args.workbook}",
                  file=sys.stderr)
            return 2
        wb_raw = _read_workbook_revenue(args.workbook)
        wb = _normalize_cols(wb_raw)
        results.extend(rule_workbook_invoice_fx(wb, args.tolerance, args.sample))
        results.append(rule_workbook_usd_fx_is_one(wb, args.tolerance, args.sample))
    else:
        print("(skipping workbook rules 1-2: --workbook not provided)")

    # ---- Warehouse rules (3, 4, 5, 6) ----
    if not args.duckdb.exists():
        print(f"ERROR: duckdb not found at {args.duckdb}", file=sys.stderr)
        return 2
    con = duckdb.connect(str(args.duckdb), read_only=True)
    try:
        results.append(rule_warehouse_item_cost_fx(con))
        results.append(rule_source_domain_mapping(con, args.period, args.sample))
        results.append(rule_subcontract_in_dm(con, args.tolerance, args.sample))
        results.append(rule_adjusted_preserves_economics(
            con, args.period, args.tolerance, args.sample))
    finally:
        con.close()

    # ---- Persist failing samples ----
    out_root = args.out_dir / args.period.replace("-", "/") / "fx_validation"
    out_root.mkdir(parents=True, exist_ok=True)
    for r in results:
        if r.sample is not None and not r.sample.is_empty():
            p = out_root / f"rule_{r.rule_id}_failures.csv"
            r.sample.write_csv(p)
            r.out_path = p

    # ---- Print summary ----
    print(f"\nSQL DB 2026 FX validation -- period={args.period}")
    print(f"workbook={args.workbook} duckdb={args.duckdb} "
          f"tolerance={args.tolerance}")
    print("-" * 72)
    for r in results:
        print(r.summary_line())
        if r.sample is not None and not r.sample.is_empty():
            print(f"  sample ({r.sample.height} of {r.failed}):")
            with pl.Config(tbl_rows=args.sample, tbl_cols=12, tbl_width_chars=140):
                print(r.sample)
            if r.out_path is not None:
                print(f"  full failures -> {r.out_path}")
    print("-" * 72)
    ok = sum(1 for r in results if r.passed)
    print(f"{ok}/{len(results)} rules passed")
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
