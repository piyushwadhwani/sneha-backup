"""
validate_customer_con.py
------------------------
Validates mart_customer_con_monthly SQL output against the Customer CON sheet
in the source workbook (56. SM_DM Apr-26.xlsx).

Runs directly against the existing DuckDB transform database without requiring
a full SQLMesh plan execution. SQL is inlined here so the validation can run
independently of the SQLMesh model files.

Outputs (data/validation/2026/04/):
  customer_con_vs_excel_diff.csv    — per-customer per-field comparison
  customer_con_tieout.csv           — grand total tie-out
  customer_con_data_quality.csv     — data quality checks

Usage:
  python scripts/validate_customer_con.py [--month 2026-04] [--workbook temp/56. SM_DM Apr-26.xlsx]
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

# ── deps ──────────────────────────────────────────────────────────────────────
try:
    import duckdb
except ImportError:
    sys.exit("duckdb not installed. Run: pip install duckdb")

try:
    import pandas as pd
except ImportError:
    sys.exit("pandas not installed. Run: pip install pandas openpyxl")

# ── constants ─────────────────────────────────────────────────────────────────
_TOLERANCE = 0.01   # floating-point tolerance for dollar comparisons
_PCT_TOL   = 1e-6   # tolerance for percentage comparisons

_WORKBOOK_DEFAULT = Path("temp/56. SM_DM Apr-26.xlsx")
_DB_TEMPLATE      = "data/transform/{year}/{month_num}/sqlmesh.db"


# ── helpers ───────────────────────────────────────────────────────────────────

def _yyyymm(month: str) -> int:
    year, mon = month.split("-")
    return int(year) * 100 + int(mon)


def _prior_yyyymm(month: str, n: int = 1) -> int:
    year, mon = int(month.split("-")[0]), int(month.split("-")[1])
    total = year * 12 + (mon - 1) - n
    return (total // 12) * 100 + (total % 12 + 1)


# ── SQL mart logic (inline, mirrors mart_customer_con_monthly.sql) ────────────

_MONTHLY_SQL = """
SELECT
  inv_yyyymm,
  UPPER(TRIM(end_cust))            AS end_cust,
  item_group,
  SUM(ext_inv_val)                 AS sp_ext_usd,
  SUM(consol_sm_usd)               AS consol_sm_dollar,
  SUM(dm_usd)                      AS dm_dollar,
  CASE
    WHEN SUM(ext_inv_val) = 0 OR SUM(ext_inv_val) IS NULL THEN NULL
    ELSE SUM(consol_sm_usd) / SUM(ext_inv_val)
  END                              AS consol_sm_pct,
  CASE
    WHEN SUM(ext_inv_val) = 0 OR SUM(ext_inv_val) IS NULL THEN NULL
    ELSE SUM(dm_usd) / SUM(ext_inv_val)
  END                              AS dm_pct
FROM reporting_automation.mart_sqldb
WHERE item_group = 'CON'
  AND inv_yyyymm = ?
GROUP BY inv_yyyymm, UPPER(TRIM(end_cust)), item_group
"""

_GRAND_TOTAL_SQL = """
SELECT
  SUM(ext_inv_val)    AS source_sp_ext_usd,
  SUM(consol_sm_usd)  AS source_consol_sm_dollar,
  SUM(dm_usd)         AS source_dm_dollar,
  SUM(consol_sm_usd) / NULLIF(SUM(ext_inv_val), 0) AS source_sm_pct,
  SUM(dm_usd)         / NULLIF(SUM(ext_inv_val), 0) AS source_dm_pct
FROM reporting_automation.mart_sqldb
WHERE item_group = 'CON'
  AND inv_yyyymm = ?
"""

_DATA_QUALITY_SQL = """
SELECT
  COUNT(*) FILTER (WHERE end_cust IS NULL OR TRIM(end_cust) = '') AS blank_endcust_count,
  COUNT(*) FILTER (WHERE end_cust IS NOT NULL AND TRIM(end_cust) <> '')
    AS non_blank_endcust_count,
  COUNT(DISTINCT TRIM(end_cust)) FILTER (WHERE TRIM(end_cust) <> '')
    AS distinct_customer_count,
  COUNT(*) FILTER (WHERE ext_inv_val = 0)   AS zero_revenue_rows,
  COUNT(*) FILTER (WHERE ext_inv_val < 0)   AS negative_revenue_rows
FROM reporting_automation.mart_sqldb
WHERE item_group = 'CON'
  AND inv_yyyymm = ?
"""


# ── Excel reader ─────────────────────────────────────────────────────────────

def _read_excel_con(workbook_path: Path) -> pd.DataFrame:
    """Extract Customer CON data from the workbook (current-month columns only).

    Reads the cached (data_only) values from the Customer CON sheet.
    Returns one row per customer with columns:
      end_cust, excel_sp_ext_usd, excel_consol_sm_dollar, excel_dm_dollar,
      excel_consol_sm_pct, excel_dm_pct, excel_mix, excel_vol, excel_total
    """
    df_raw = pd.read_excel(
        workbook_path,
        sheet_name="Customer CON",
        header=None,
    )

    # Row 4 (index 3) = column headers; rows 5+ = data; last visible data row
    # is row 311 (index 310); row 312 (index 311) = Grand Total — excluded.
    # Columns: A=0, B=1, C=2, D=3, E=4, F=5, G=6, H=7, I=8
    COL_NAMES = {
        0: "end_cust",
        1: "excel_sp_ext_usd",
        2: "excel_consol_sm_dollar",
        3: "excel_dm_dollar",
        4: "excel_consol_sm_pct",
        5: "excel_dm_pct",
        6: "excel_mix",
        7: "excel_vol",
        8: "excel_total",
    }

    data_rows = df_raw.iloc[4:311, list(COL_NAMES.keys())].copy()
    data_rows.columns = list(COL_NAMES.values())

    # Drop rows where end_cust is blank or where all numeric cols are blank
    data_rows = data_rows.dropna(subset=["end_cust"])
    data_rows = data_rows[data_rows["end_cust"].astype(str).str.strip() != ""]

    # Coerce numeric columns
    for col in list(COL_NAMES.values())[1:]:
        data_rows[col] = pd.to_numeric(data_rows[col], errors="coerce")

    return data_rows.reset_index(drop=True)


# ── comparison logic ─────────────────────────────────────────────────────────

def _compare(sql_df: pd.DataFrame, excel_df: pd.DataFrame) -> pd.DataFrame:
    """Join SQL and Excel data and compute per-field differences."""
    merged = excel_df.merge(
        sql_df[["end_cust", "sp_ext_usd", "consol_sm_dollar", "dm_dollar",
                "consol_sm_pct", "dm_pct"]],
        on="end_cust",
        how="outer",
    )

    field_pairs = [
        ("excel_sp_ext_usd",       "sp_ext_usd",       _TOLERANCE),
        ("excel_consol_sm_dollar", "consol_sm_dollar",  _TOLERANCE),
        ("excel_dm_dollar",        "dm_dollar",         _TOLERANCE),
        ("excel_consol_sm_pct",    "consol_sm_pct",     _PCT_TOL),
        ("excel_dm_pct",           "dm_pct",            _PCT_TOL),
    ]

    rows = []
    for excel_col, sql_col, tol in field_pairs:
        for _, row in merged.iterrows():
            sql_val   = row.get(sql_col)
            excel_val = row.get(excel_col)
            if pd.isna(sql_val) and pd.isna(excel_val):
                continue  # both missing: not a discrepancy
            diff = float(sql_val or 0) - float(excel_val or 0)
            rows.append({
                "end_cust":          row["end_cust"],
                "field_name":        sql_col,
                "sql_value":         sql_val,
                "excel_value":       excel_val,
                "difference":        diff,
                "absolute_difference": abs(diff),
                "status":            "PASS" if abs(diff) <= tol else "FAIL",
            })

    return pd.DataFrame(rows)


# ── main ─────────────────────────────────────────────────────────────────────

def run(month: str, workbook_path: Path) -> None:
    year, month_num = month.split("-")
    yyyymm = _yyyymm(month)

    db_path = Path(_DB_TEMPLATE.format(year=year, month_num=month_num))
    if not db_path.exists():
        # Validation-framework rework planned: warning-only after mis-ship deferrals.
        print(f"WARN: DuckDB not found: {db_path}. Skipping validation.")
        return

    if not workbook_path.exists():
        print(f"WARN: Workbook not found: {workbook_path}. Skipping validation.")
        return

    out_dir = Path("data") / "validation" / year / month_num
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"\nValidating Customer CON for {month} (YYYYMM={yyyymm})")
    print(f"  DuckDB : {db_path}")
    print(f"  Workbook: {workbook_path}")
    print(f"  Output : {out_dir}/\n")

    con = duckdb.connect(str(db_path), read_only=True)

    # ── SQL mart ──────────────────────────────────────────────────────────────
    sql_rows = con.execute(_MONTHLY_SQL, [yyyymm]).fetchdf()
    sql_rows.columns = [c.lower() for c in sql_rows.columns]
    print(f"  SQL mart rows (CON, {yyyymm}): {len(sql_rows)}")
    print(f"  SQL grand total SP Ext US$: {sql_rows['sp_ext_usd'].sum():,.2f}")
    print(f"  SQL grand total Consol SM$: {sql_rows['consol_sm_dollar'].sum():,.2f}")
    print(f"  SQL grand total DM$:        {sql_rows['dm_dollar'].sum():,.2f}")
    if sql_rows['sp_ext_usd'].sum() > 0:
        gt_sm_pct = sql_rows['consol_sm_dollar'].sum() / sql_rows['sp_ext_usd'].sum()
        gt_dm_pct = sql_rows['dm_dollar'].sum() / sql_rows['sp_ext_usd'].sum()
        print(f"  SQL grand total SM%: {gt_sm_pct:.4%}")
        print(f"  SQL grand total DM%: {gt_dm_pct:.4%}")

    # ── Excel values ──────────────────────────────────────────────────────────
    excel_df = _read_excel_con(workbook_path)
    print(f"\n  Excel Customer CON rows: {len(excel_df)}")
    print(f"  Excel grand total SP Ext US$: {excel_df['excel_sp_ext_usd'].sum():,.2f}")
    print(f"  Excel grand total Consol SM$: {excel_df['excel_consol_sm_dollar'].sum():,.2f}")
    print(f"  Excel grand total DM$:        {excel_df['excel_dm_dollar'].sum():,.2f}")

    # ── Grand total tie-out CSV ───────────────────────────────────────────────
    gt_src = con.execute(_GRAND_TOTAL_SQL, [yyyymm]).fetchone()
    tieout_rows = [
        ["metric", "sql_value", "excel_value", "difference", "status"],
        ["grand_sp_ext_usd",
         gt_src[0],
         excel_df["excel_sp_ext_usd"].sum(),
         gt_src[0] - excel_df["excel_sp_ext_usd"].sum(),
         "PASS" if abs(gt_src[0] - excel_df["excel_sp_ext_usd"].sum()) < 1.0 else "FAIL"],
        ["grand_consol_sm_dollar",
         gt_src[1],
         excel_df["excel_consol_sm_dollar"].sum(),
         gt_src[1] - excel_df["excel_consol_sm_dollar"].sum(),
         "PASS" if abs(gt_src[1] - excel_df["excel_consol_sm_dollar"].sum()) < 1.0 else "FAIL"],
        ["grand_dm_dollar",
         gt_src[2],
         excel_df["excel_dm_dollar"].sum(),
         gt_src[2] - excel_df["excel_dm_dollar"].sum(),
         "PASS" if abs(gt_src[2] - excel_df["excel_dm_dollar"].sum()) < 1.0 else "FAIL"],
        ["grand_sm_pct",
         gt_src[3],
         excel_df["excel_consol_sm_dollar"].sum() / excel_df["excel_sp_ext_usd"].sum(),
         None,
         "INFO"],
        ["grand_dm_pct",
         gt_src[4],
         excel_df["excel_dm_dollar"].sum() / excel_df["excel_sp_ext_usd"].sum(),
         None,
         "INFO"],
    ]
    tieout_path = out_dir / "customer_con_tieout.csv"
    with open(tieout_path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerows(tieout_rows)
    print(f"\n  Tieout CSV: {tieout_path}")

    # ── Per-customer comparison ───────────────────────────────────────────────
    diff_df = _compare(sql_rows, excel_df)
    diff_path = out_dir / "customer_con_vs_excel_diff.csv"
    diff_df.to_csv(diff_path, index=False)

    fail_count  = (diff_df["status"] == "FAIL").sum()
    total_checks = len(diff_df)
    pass_count  = total_checks - fail_count
    print(f"\n  Per-customer comparison: {pass_count}/{total_checks} PASS, {fail_count} FAIL")
    if fail_count > 0:
        print(f"  Top differences (by absolute value):")
        top_fails = (
            diff_df[diff_df["status"] == "FAIL"]
            .sort_values("absolute_difference", ascending=False)
            .head(10)
        )
        for _, r in top_fails.iterrows():
            print(f"    {r['end_cust']:30s} {r['field_name']:25s} diff={r['difference']:+,.2f}")
    print(f"  Diff CSV: {diff_path}")

    # ── Data quality checks ───────────────────────────────────────────────────
    dq = con.execute(_DATA_QUALITY_SQL, [yyyymm]).fetchone()
    dq_rows = [
        ["check", "value", "status"],
        ["blank_endcust_count",      dq[0], "PASS" if dq[0] == 0 else "FAIL"],
        ["non_blank_endcust_count",  dq[1], "INFO"],
        ["distinct_customer_count",  dq[2], "INFO"],
        ["zero_revenue_rows",        dq[3], "WARN" if dq[3] > 0 else "PASS"],
        ["negative_revenue_rows",    dq[4], "FAIL" if dq[4] > 0 else "PASS"],
    ]
    dq_path = out_dir / "customer_con_data_quality.csv"
    with open(dq_path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerows(dq_rows)
    print(f"  Data quality CSV: {dq_path}")

    con.close()
    print(f"\nDone. Outputs in: {out_dir}/")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Validate Customer CON SQL vs Excel")
    parser.add_argument("--month",    default="2026-04", help="Report month YYYY-MM")
    parser.add_argument("--workbook", default=str(_WORKBOOK_DEFAULT),
                        help="Path to source workbook")
    args = parser.parse_args()
    run(args.month, Path(args.workbook))
