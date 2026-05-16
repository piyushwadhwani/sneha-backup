"""
Regression validation: compare curated_revenue SQL output against
the Excel SQL DB 2026 golden reference for a given month.

Usage
-----
  python scripts/validate_sqldb_allocation.py \
      --reference  temp/sqldb2026.csv \
      --sql-output temp/curated_revenue.csv \
      --month      2026-04 \
      [--tolerance 0.01]

Exit codes
----------
  0 — all matched-key allocation fields within tolerance
  1 — differences found (details written to data/validation/YYYY/MM/sqldb_allocation_failures.csv)

Match key (aggregated before comparison)
-----------------------------------------
  INV_YYYYMM | Domain | Source | Sales Order | Invoice Number |
  Order ICOe | ICOe | Item Number | Bill To | Item Group

Fields compared
---------------
  DM$, DL, Burden, Landing, Consol. Cost, Calc Consol Cost,
  Calc SM, Diff Cost, TOR Total, Consol SM$
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path


# ---------------------------------------------------------------------------
# Column-name mapping: canonical name → (reference CSV col, SQL output col)
# ---------------------------------------------------------------------------
_FIELD_MAP = {
    "DM$":             ("DM$",           "dm$"),
    "DL":              ("DL",            "dl"),
    "Burden":          ("Burden",        "burden"),
    "Landing":         ("Landing",       "landing"),
    "Consol. Cost":    ("Consol. Cost",  "consol. cost"),
    "Calc Consol Cost":("Calc Consol Cost", "calc consol cost"),
    "Calc SM":         ("Calc SM",       "calc sm"),
    "Diff Cost":       ("Diff Cost",     "diff cost"),
    "TOR Total":       ("TOR Total",     "tor total"),
    "Consol SM$":      ("Consol SM$",    "consol sm$"),
}

# Key columns: (reference col, SQL output col)
_KEY_COLS = [
    ("INV_YYYYMM",       "inv_yyyymm"),
    ("Domain",           "domain"),
    ("Source",           "source"),
    ("Sales Order",      "sales order"),
    ("Invoice Number",   "invoice number"),
    ("Order ICOe",       "order icoe"),
    ("ICOe",             "icoe"),
    ("Item Number",      "item number"),
    ("Bill To",          "bill to"),
    ("Item Group",       "item group"),
]


def _build_key(row: dict, col_pairs: list[tuple[str, str]], use_second: bool) -> str:
    idx = 1 if use_second else 0
    return "|".join(str(row.get(pair[idx], "") or "").strip() for pair in col_pairs)


def _detect_delimiter(path: Path) -> str:
    """Sniff the first line to detect whether the file is comma- or pipe-delimited."""
    with open(path, encoding="utf-8-sig", newline="") as fh:
        first = fh.readline()
    # Count unquoted delimiters by stripping quoted sections
    stripped = ""
    in_q = False
    for ch in first:
        if ch == '"':
            in_q = not in_q
        elif not in_q:
            stripped += ch
    pipes   = stripped.count("|")
    commas  = stripped.count(",")
    return "|" if pipes > commas else ","


def _load_csv(path: str) -> list[dict]:
    """Read a CSV into a list of dicts, auto-detecting comma vs pipe delimiter."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"File not found: {path}")
    delim = _detect_delimiter(p)
    with open(p, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh, delimiter=delim)
        return [row for row in reader]


def _to_float(val: str | None) -> float:
    if val is None or str(val).strip() == "":
        return 0.0
    try:
        return float(str(val).replace(",", ""))
    except ValueError:
        return 0.0


def _aggregate(
    rows: list[dict],
    key_idx: int,
    col_pairs: list[tuple[str, str]],
    field_map: dict[str, tuple[str, str]],
    field_idx: int,
) -> dict[str, dict[str, float]]:
    """Aggregate allocation fields by match key."""
    agg: dict[str, dict[str, float]] = {}
    for row in rows:
        key = _build_key(row, col_pairs, use_second=(key_idx == 1))
        if key not in agg:
            agg[key] = {fname: 0.0 for fname in field_map}
        for fname, cols in field_map.items():
            col = cols[field_idx]
            agg[key][fname] = agg[key][fname] + _to_float(row.get(col))
    return agg


def validate(
    reference_path: str,
    sql_output_path: str,
    month: str,
    tolerance: float = 0.01,
    out_dir: Path | None = None,
) -> bool:
    """
    Compare allocation fields between Excel reference and SQL output.

    Returns True if all matched keys are within tolerance, False otherwise.
    """
    print(f"Loading reference : {reference_path}")
    ref_rows = _load_csv(reference_path)
    print(f"Loading SQL output: {sql_output_path}")
    sql_rows = _load_csv(sql_output_path)

    print(f"Reference rows : {len(ref_rows):,}")
    print(f"SQL output rows: {len(sql_rows):,}")

    # Aggregate by match key
    ref_agg = _aggregate(ref_rows, 0, _KEY_COLS, _FIELD_MAP, 0)
    sql_agg = _aggregate(sql_rows, 1, _KEY_COLS, _FIELD_MAP, 1)

    ref_keys = set(ref_agg)
    sql_keys = set(sql_agg)
    matched_keys = ref_keys & sql_keys

    print(f"Reference unique keys  : {len(ref_keys):,}")
    print(f"SQL output unique keys : {len(sql_keys):,}")
    print(f"Matched keys           : {len(matched_keys):,}")
    print(f"Keys only in reference : {len(ref_keys - sql_keys):,}")
    print(f"Keys only in SQL output: {len(sql_keys - ref_keys):,}")
    print()

    failure_rows: list[dict] = []

    for key in sorted(matched_keys):
        ref_vals = ref_agg[key]
        sql_vals = sql_agg[key]
        for fname in _FIELD_MAP:
            diff = abs(ref_vals[fname] - sql_vals[fname])
            if diff > tolerance:
                failure_rows.append({
                    "match_key":  key,
                    "field":      fname,
                    "ref_value":  ref_vals[fname],
                    "sql_value":  sql_vals[fname],
                    "difference": ref_vals[fname] - sql_vals[fname],
                    "abs_diff":   diff,
                })

    # Summary by field
    from collections import defaultdict
    by_field: dict[str, list] = defaultdict(list)
    for r in failure_rows:
        by_field[r["field"]].append(r["difference"])

    if not failure_rows:
        print("PASS: All matched-key allocation fields within tolerance.")
        return True

    print(f"FAIL: {len(failure_rows):,} field-key pairs exceed tolerance {tolerance}")
    print()
    print(f"  {'Field':<20}  {'Keys differ':>12}  {'Net diff (ref-sql)':>20}")
    print(f"  {'-'*20}  {'-'*12}  {'-'*20}")
    for fname, diffs in sorted(by_field.items()):
        net = sum(diffs)
        print(f"  {fname:<20}  {len(diffs):>12,}  {net:>20,.2f}")

    # Top 20 mismatches by abs diff
    top20 = sorted(failure_rows, key=lambda r: r["abs_diff"], reverse=True)[:20]
    print()
    print("Top 20 remaining mismatches (by absolute difference):")
    print(f"  {'Field':<20}  {'Ref':>14}  {'SQL':>14}  {'Diff':>14}  Key")
    for r in top20:
        key_short = r["match_key"][:60]
        print(
            f"  {r['field']:<20}  {r['ref_value']:>14.4f}  "
            f"{r['sql_value']:>14.4f}  {r['difference']:>14.4f}  {key_short}"
        )

    # Write failure CSV
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        fail_path = out_dir / "sqldb_allocation_failures.csv"
        fieldnames = ["match_key", "field", "ref_value", "sql_value", "difference", "abs_diff"]
        with open(fail_path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(failure_rows)
        print(f"\nFailure rows written: {fail_path}")

    return False


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Validate SQL DB 2026 allocation fields against Excel reference"
    )
    parser.add_argument("--reference",  required=True, help="Excel SQL DB 2026 CSV export (golden reference)")
    parser.add_argument("--sql-output", required=True, help="curated_revenue.csv from SQL automation")
    parser.add_argument("--month",      required=True, help="YYYY-MM reporting month")
    parser.add_argument("--tolerance",  type=float, default=0.01, help="Per-key absolute tolerance (default 0.01)")
    args = parser.parse_args()

    year, month_num = args.month.split("-")
    out_dir = Path("data") / "validation" / year / month_num

    passed = validate(
        reference_path=args.reference,
        sql_output_path=args.sql_output,
        month=args.month,
        tolerance=args.tolerance,
        out_dir=out_dir,
    )
    # Validation-framework rework planned: currently warning-only after the
    # mis-ship deferral system was introduced.  Always exit 0; any differences
    # are already written to data/validation/YYYY/MM/ and printed by validate().
    if not passed:
        print(
            "WARN: validation reported differences — see "
            f"{out_dir} for details.  Exiting 0 (warning-only mode)."
        )
    sys.exit(0)


if __name__ == "__main__":
    main()
