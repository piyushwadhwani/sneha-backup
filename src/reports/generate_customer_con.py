"""
generate_customer_con.py
------------------------
Generates the Customer CON Excel output.

Data source: data/reporting/reporting.db (built by run_finalize → build_reporting_db).
The wide pivot (current month + M1–M4 history, mix/vol/total bridge) is built
inline from all_revenue, replicating mart_customer_con_wide + mart_customer_con_bridge.

Public API
----------
generate_customer_con(month, config, reporting_db_path=None) -> str
    Builds the wide pivot from all_revenue, validates grand totals, writes
    the Customer CON Excel sheet, runs post-write checks, writes validation
    CSVs. Returns the path to the workbook.

Output files (example for 2026-04, v1)
---------------------------------------
  output/2026/04/v1/customer_con_2026_04_v1.xlsx
  data/validation/2026/04/customer_con_pre_write_validation.csv
  data/validation/2026/04/customer_con_excel_write_validation.csv
  data/validation/2026/04/customer_con_generated_vs_existing_excel_diff.csv
    (last file only if temp/56. SM_DM Apr-26.xlsx or similar is found)

Standalone usage
----------------
  python src/reports/generate_customer_con.py --month 2026-04
"""
from __future__ import annotations

import argparse
import csv
import logging
import sys
from datetime import datetime
from pathlib import Path

import duckdb

logger = logging.getLogger(__name__)

# ── formatting constants ──────────────────────────────────────────────────────
_CURRENCY_FMT  = "#,##0.00"
_PCT_FMT       = "0.00%"
_INT_FMT       = "#,##0"
_DOLLAR_TOL    = 0.01
_GRAND_TOL     = 1.0
_PCT_TOL       = 1e-6

_ALT_FILL_COLOR    = "F0F7FF"
_HEADER_FILL_COLOR = "D9E1F2"
_TOTAL_FILL_COLOR  = "BDD7EE"

_MONTH_SHORT = ["Jan","Feb","Mar","Apr","May","Jun",
                "Jul","Aug","Sep","Oct","Nov","Dec"]


# ── column layout ─────────────────────────────────────────────────────────────

_CURRENT_COLS = [
    ("end_cust",                "EndCust",      None,          36),
    ("current_sp_ext_usd",      "SP Ext US$",   _CURRENCY_FMT, 16),
    ("current_consol_sm_dollar","Consol SM$",   _CURRENCY_FMT, 16),
    ("current_dm_dollar",       "DM$",          _CURRENCY_FMT, 16),
    ("current_consol_sm_pct",   "SM%",          _PCT_FMT,       9),
    ("current_dm_pct",          "DM%",          _PCT_FMT,       9),
    ("mix",                     "Mix",          _PCT_FMT,       9),
    ("vol",                     "Vol",          _PCT_FMT,       9),
    ("total",                   "Total",        _PCT_FMT,       9),
]

_HIST_COLS = [
    ("{pfx}_sp_ext_usd",    "SP Ext US$",  _CURRENCY_FMT, 16),
    ("{pfx}_consol_sm_pct", "SM%",         _PCT_FMT,       9),
    ("{pfx}_dm_pct",        "DM%",         _PCT_FMT,       9),
]


def _build_col_spec(hist_count: int = 4) -> list[tuple]:
    """Build column spec with `hist_count` history months (m1..m{hist_count})."""
    spec = list(_CURRENT_COLS)
    for i in range(1, hist_count + 1):
        pfx = f"m{i}"
        spec.append((None, "", None, 2))
        for template_col, label, fmt, width in _HIST_COLS:
            spec.append((template_col.format(pfx=pfx), label, fmt, width))
    return spec


def _build_month_window(m0: str) -> list[str]:
    """
    Return [current, m1, m2, ...] going back to January of the same year.

    January exception: when current is January, also append prior December
    (so the bridge always has at least one prior month to compare against).

    Examples:
      '202604' -> ['202604', '202603', '202602', '202601']
      '202612' -> ['202612', '202611', ..., '202601']           (12 entries)
      '202601' -> ['202601', '202512']                           (Jan exception)
    """
    year, mm = int(m0[:4]), int(m0[4:])
    months = [f"{year:04d}{m:02d}" for m in range(mm, 0, -1)]
    if mm == 1:
        months.append(f"{year - 1:04d}12")
    return months


# ── helpers ───────────────────────────────────────────────────────────────────

def _yyyymm_to_label(yyyymm) -> str:
    """202604 → 'Apr-26'"""
    try:
        yyyymm_int = int(yyyymm)
        year  = yyyymm_int // 100
        month = yyyymm_int % 100
        return f"{_MONTH_SHORT[month - 1]}-{str(year)[2:]}"
    except (TypeError, ValueError, IndexError):
        return str(yyyymm) if yyyymm is not None else ""


def _safe_float(val) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        return None if f != f else f
    except (TypeError, ValueError):
        return None


def _open_reporting_db(reporting_db_path: str) -> duckdb.DuckDBPyConnection:
    db = Path(reporting_db_path)
    if not db.exists():
        raise FileNotFoundError(
            f"reporting.db not found: {db}\n"
            "Run run_finalize() to build it."
        )
    return duckdb.connect(str(db), read_only=True)




def _build_wide_sql(months: list[str]) -> str:
    """
    Build a SQL query against curated_revenue_ytd (or all_revenue) that produces
    one row per end_cust with current month columns, mix/vol/total bridge, and
    a variable number of historical month columns m1..m{N-1}.

    `months[0]` is the current month; `months[1:]` are the prior months in
    descending chronological order. The customer universe is every end_cust
    with CON activity in any month of the window.
    """
    if not months:
        raise ValueError("months must be non-empty")
    m0 = months[0]
    m1 = months[1] if len(months) > 1 else None
    all_months_csv = ", ".join(f"'{m}'" for m in months)

    # Historical column SELECTs (m1..m{N-1})
    hist_select_parts: list[str] = []
    for i, mm in enumerate(months[1:], start=1):
        hist_select_parts.append(
            f"            '{mm}' AS m{i}_yyyymm,\n"
            f"            MAX(CASE WHEN m.finalized_yyyymm = '{mm}' THEN m.sp_ext_usd    END) AS m{i}_sp_ext_usd,\n"
            f"            MAX(CASE WHEN m.finalized_yyyymm = '{mm}' THEN m.consol_sm_pct END) AS m{i}_consol_sm_pct,\n"
            f"            MAX(CASE WHEN m.finalized_yyyymm = '{mm}' THEN m.dm_pct        END) AS m{i}_dm_pct"
        )
    hist_select_sql = (",\n\n" + ",\n\n".join(hist_select_parts)) if hist_select_parts else ""

    # Bridge (mix / vol) depends on prior month m1
    if m1 is not None:
        bridge_sql = f"""
            -- Mix: (cur_sm% - pri_sm%) * cur_rev / grand_total_cur_rev
            CASE
                WHEN ct.gt_cur_rev = 0 OR ct.gt_cur_rev IS NULL THEN 0
                WHEN MAX(CASE WHEN m.finalized_yyyymm = '{m1}' THEN 1 END) IS NULL THEN 0
                ELSE (  MAX(CASE WHEN m.finalized_yyyymm = '{m0}' THEN m.consol_sm_pct END)
                      - MAX(CASE WHEN m.finalized_yyyymm = '{m1}' THEN m.consol_sm_pct END))
                     * MAX(CASE WHEN m.finalized_yyyymm = '{m0}' THEN m.sp_ext_usd END)
                     / ct.gt_cur_rev
            END AS mix,

            -- Vol: (cur_rev/gt_cur - pri_rev/gt_pri) * (pri_sm% - gt_pri_sm%)
            CASE
                WHEN ct.gt_cur_rev = 0 OR ct.gt_cur_rev IS NULL THEN 0
                WHEN pt.gt_pri_rev  = 0 OR pt.gt_pri_rev  IS NULL THEN 0
                WHEN MAX(CASE WHEN m.finalized_yyyymm = '{m1}' THEN 1 END) IS NULL THEN 0
                ELSE (  MAX(CASE WHEN m.finalized_yyyymm = '{m0}' THEN m.sp_ext_usd END) / ct.gt_cur_rev
                      - MAX(CASE WHEN m.finalized_yyyymm = '{m1}' THEN m.sp_ext_usd END) / pt.gt_pri_rev)
                     * (MAX(CASE WHEN m.finalized_yyyymm = '{m1}' THEN m.consol_sm_pct END)
                        - pt.gt_pri_sm_pct)
            END AS vol"""
        prior_totals_cte = f"""
    prior_totals AS (
        SELECT
            SUM(sp_ext_usd) AS gt_pri_rev,
            CASE WHEN SUM(sp_ext_usd) = 0 OR SUM(sp_ext_usd) IS NULL THEN NULL
                 ELSE SUM(consol_sm_dollar) / SUM(sp_ext_usd) END AS gt_pri_sm_pct
        FROM monthly WHERE finalized_yyyymm = '{m1}'
    ),"""
    else:
        bridge_sql = "            CAST(0 AS DOUBLE) AS mix,\n            CAST(0 AS DOUBLE) AS vol"
        prior_totals_cte = """
    prior_totals AS (
        SELECT CAST(NULL AS DOUBLE) AS gt_pri_rev, CAST(NULL AS DOUBLE) AS gt_pri_sm_pct
    ),"""

    return f"""
    WITH monthly AS (
        SELECT
            finalized_yyyymm,
            UPPER(TRIM(end_cust))                                     AS end_cust,
            SUM(ext_inv_val)                                          AS sp_ext_usd,
            SUM(consol_sm_usd)                                        AS consol_sm_dollar,
            SUM(dm_usd)                                               AS dm_dollar,
            CASE WHEN SUM(ext_inv_val) = 0 OR SUM(ext_inv_val) IS NULL THEN NULL
                 ELSE SUM(consol_sm_usd) / SUM(ext_inv_val)           END AS consol_sm_pct,
            CASE WHEN SUM(ext_inv_val) = 0 OR SUM(ext_inv_val) IS NULL THEN NULL
                 ELSE SUM(dm_usd) / SUM(ext_inv_val)                  END AS dm_pct
        FROM all_revenue
        WHERE item_group = 'CON'
          AND finalized_yyyymm IN ({all_months_csv})
        GROUP BY finalized_yyyymm, UPPER(TRIM(end_cust))
    ),
    current_totals AS (
        SELECT
            SUM(sp_ext_usd)      AS gt_cur_rev,
            CASE WHEN SUM(sp_ext_usd) = 0 OR SUM(sp_ext_usd) IS NULL THEN NULL
                 ELSE SUM(consol_sm_dollar) / SUM(sp_ext_usd)         END AS gt_cur_sm_pct
        FROM monthly WHERE finalized_yyyymm = '{m0}'
    ),{prior_totals_cte}
    customer_universe AS (
        SELECT DISTINCT end_cust FROM monthly
        WHERE end_cust IS NOT NULL AND TRIM(end_cust) <> ''
    ),
    pivoted AS (
        SELECT
            u.end_cust,
            '{m0}'                                                                  AS current_yyyymm,
            MAX(CASE WHEN m.finalized_yyyymm = '{m0}' THEN m.sp_ext_usd      END)  AS current_sp_ext_usd,
            MAX(CASE WHEN m.finalized_yyyymm = '{m0}' THEN m.consol_sm_dollar END) AS current_consol_sm_dollar,
            MAX(CASE WHEN m.finalized_yyyymm = '{m0}' THEN m.dm_dollar        END) AS current_dm_dollar,
            MAX(CASE WHEN m.finalized_yyyymm = '{m0}' THEN m.consol_sm_pct    END) AS current_consol_sm_pct,
            MAX(CASE WHEN m.finalized_yyyymm = '{m0}' THEN m.dm_pct           END) AS current_dm_pct,

{bridge_sql}{hist_select_sql}

        FROM customer_universe u
        LEFT JOIN monthly m ON u.end_cust = m.end_cust
        CROSS JOIN current_totals ct
        CROSS JOIN prior_totals pt
        GROUP BY
            u.end_cust,
            ct.gt_cur_rev, ct.gt_cur_sm_pct,
            pt.gt_pri_rev, pt.gt_pri_sm_pct
    )
    SELECT
        *,
        COALESCE(mix, 0) + COALESCE(vol, 0) AS total
    FROM pivoted
    ORDER BY COALESCE(current_sp_ext_usd, 0) DESC
    """


# ── mart readers ──────────────────────────────────────────────────────────────

def _read_mart(con: duckdb.DuckDBPyConnection, yyyymm_str: str) -> tuple[list[dict], list[str]]:
    """
    Build the mart_customer_con_wide equivalent from all_revenue and return
    (rows, months) where months[0] is the current month and months[1:] are
    the historical months covered (in descending chronological order).
    """
    months = _build_month_window(yyyymm_str)
    sql = _build_wide_sql(months)
    result = con.execute(sql)
    cols = [d[0] for d in result.description]
    rows = [dict(zip(cols, row)) for row in result.fetchall()]
    return rows, months


def _read_source_totals(con: duckdb.DuckDBPyConnection, yyyymm_str: str) -> dict:
    """Grand totals for CON from all_revenue (authoritative source)."""
    row = con.execute(
        """
        SELECT
            SUM(ext_inv_val)   AS sp_ext_usd,
            SUM(consol_sm_usd) AS consol_sm_dollar,
            SUM(dm_usd)        AS dm_dollar
        FROM all_revenue
        WHERE item_group = 'CON' AND finalized_yyyymm = ?
        """,
        [yyyymm_str],
    ).fetchone()
    return {
        "sp_ext_usd":       _safe_float(row[0]) or 0.0,
        "consol_sm_dollar": _safe_float(row[1]) or 0.0,
        "dm_dollar":        _safe_float(row[2]) or 0.0,
    }


# ── pre-write validation ──────────────────────────────────────────────────────

def _validate_pre_write(rows: list[dict], source_totals: dict) -> list[dict]:
    mart_sp = sum(_safe_float(r.get("current_sp_ext_usd")) or 0 for r in rows)
    mart_sm = sum(_safe_float(r.get("current_consol_sm_dollar")) or 0 for r in rows)
    mart_dm = sum(_safe_float(r.get("current_dm_dollar")) or 0 for r in rows)

    checks = []
    for metric, mart_val, src_val in [
        ("grand_sp_ext_usd",       mart_sp, source_totals["sp_ext_usd"]),
        ("grand_consol_sm_dollar", mart_sm, source_totals["consol_sm_dollar"]),
        ("grand_dm_dollar",        mart_dm, source_totals["dm_dollar"]),
    ]:
        diff   = mart_val - src_val
        status = "PASS" if abs(diff) < _GRAND_TOL else "FAIL"
        checks.append({
            "check":        metric,
            "mart_value":   mart_val,
            "source_value": src_val,
            "difference":   diff,
            "status":       status,
        })

    if mart_sp > 0:
        mart_sm_pct = mart_sm / mart_sp
        src_sm_pct  = (source_totals["consol_sm_dollar"] / source_totals["sp_ext_usd"]
                       if source_totals["sp_ext_usd"] else None)
        checks.append({
            "check":        "grand_sm_pct",
            "mart_value":   mart_sm_pct,
            "source_value": src_sm_pct,
            "difference":   None,
            "status":       "INFO",
        })
        mart_dm_pct = mart_dm / mart_sp
        src_dm_pct  = (source_totals["dm_dollar"] / source_totals["sp_ext_usd"]
                       if source_totals["sp_ext_usd"] else None)
        checks.append({
            "check":        "grand_dm_pct",
            "mart_value":   mart_dm_pct,
            "source_value": src_dm_pct,
            "difference":   None,
            "status":       "INFO",
        })

    blank_cust = sum(1 for r in rows if not str(r.get("end_cust") or "").strip())
    checks.append({
        "check":        "blank_endcust_count",
        "mart_value":   blank_cust,
        "source_value": 0,
        "difference":   blank_cust,
        "status":       "PASS" if blank_cust == 0 else "FAIL",
    })
    return checks


# ── Excel sheet writer ────────────────────────────────────────────────────────

def _block_for(mart_col: str | None) -> str | None:
    """Map a mart column name to its block key ('current' or 'm1','m2',...)."""
    if not mart_col:
        return None
    if mart_col == "end_cust" or mart_col.startswith("current_") or mart_col in ("mix", "vol", "total"):
        return "current"
    head = mart_col.split("_", 1)[0]
    if len(head) > 1 and head[0] == "m" and head[1:].isdigit():
        return head
    return None


def _write_sheet(ws, rows: list[dict], col_spec: list[tuple], yyyymm_values: dict) -> None:
    from openpyxl.styles import Alignment, Font, PatternFill

    bold_font  = Font(bold=True)
    hdr_fill   = PatternFill("solid", fgColor=_HEADER_FILL_COLOR)
    alt_fill   = PatternFill("solid", fgColor=_ALT_FILL_COLOR)
    total_fill = PatternFill("solid", fgColor=_TOTAL_FILL_COLOR)
    left_align = Alignment(horizontal="left")

    for col_idx, (_, _, _, width) in enumerate(col_spec, start=1):
        col_letter = ws.cell(row=1, column=col_idx).column_letter
        ws.column_dimensions[col_letter].width = width

    for col_idx, (mart_col, _, _, _) in enumerate(col_spec, start=1):
        if mart_col is None:
            continue
        block = _block_for(mart_col)
        if block and block in yyyymm_values and mart_col != "end_cust":
            cell = ws.cell(row=1, column=col_idx, value=yyyymm_values[block])
            cell.font = bold_font
            cell.number_format = _INT_FMT

    written_blocks: set[str] = set()
    for col_idx, (mart_col, _, _, _) in enumerate(col_spec, start=1):
        if mart_col is None or mart_col == "end_cust":
            continue
        block = _block_for(mart_col)
        if block and block in yyyymm_values and block not in written_blocks:
            cell = ws.cell(row=2, column=col_idx,
                           value=_yyyymm_to_label(yyyymm_values[block]))
            cell.font = bold_font
            written_blocks.add(block)

    for col_idx, (_, label, _, _) in enumerate(col_spec, start=1):
        if not label:
            continue
        cell = ws.cell(row=3, column=col_idx, value=label)
        cell.font    = bold_font
        cell.fill    = hdr_fill
        cell.alignment = Alignment(horizontal="center" if col_idx > 1 else "left",
                                   wrap_text=True)

    DATA_START = 4
    for row_offset, record in enumerate(rows):
        excel_row = DATA_START + row_offset
        fill = alt_fill if row_offset % 2 == 1 else None

        for col_idx, (mart_col, _, fmt, _) in enumerate(col_spec, start=1):
            if mart_col is None:
                continue
            raw_val = record.get(mart_col)
            val     = _safe_float(raw_val) if fmt else raw_val

            cell = ws.cell(row=excel_row, column=col_idx, value=val)
            if fill:
                cell.fill = fill
            if fmt:
                cell.number_format = fmt
            if col_idx == 1:
                cell.alignment = left_align

    total_row = DATA_START + len(rows)

    sum_col_indices = {
        col_idx
        for col_idx, (mart_col, _, fmt, _) in enumerate(col_spec, start=1)
        if fmt == _CURRENCY_FMT and mart_col is not None
    }

    ws.cell(row=total_row, column=1, value="Grand Total").font = bold_font

    for col_idx, (mart_col, _, fmt, _) in enumerate(col_spec, start=1):
        if mart_col is None or col_idx == 1:
            continue
        cell = ws.cell(row=total_row, column=col_idx)
        if col_idx in sum_col_indices:
            col_letter = ws.cell(row=1, column=col_idx).column_letter
            cell.value  = (
                f"=SUM({col_letter}{DATA_START}:{col_letter}{total_row - 1})"
            )
            cell.number_format = _CURRENCY_FMT
        elif fmt == _PCT_FMT:
            if mart_col == "current_consol_sm_pct":
                sm_col  = ws.cell(row=1, column=3).column_letter
                rev_col = ws.cell(row=1, column=2).column_letter
                cell.value = (
                    f"=IFERROR(SUM({sm_col}{DATA_START}:{sm_col}{total_row-1})"
                    f"/SUM({rev_col}{DATA_START}:{rev_col}{total_row-1}),\"\")"
                )
                cell.number_format = _PCT_FMT
            elif mart_col == "current_dm_pct":
                dm_col  = ws.cell(row=1, column=4).column_letter
                rev_col = ws.cell(row=1, column=2).column_letter
                cell.value = (
                    f"=IFERROR(SUM({dm_col}{DATA_START}:{dm_col}{total_row-1})"
                    f"/SUM({rev_col}{DATA_START}:{rev_col}{total_row-1}),\"\")"
                )
                cell.number_format = _PCT_FMT
            elif mart_col in ("mix", "vol", "total"):
                col_letter = ws.cell(row=1, column=col_idx).column_letter
                cell.value = (
                    f"=SUM({col_letter}{DATA_START}:{col_letter}{total_row - 1})"
                )
                cell.number_format = _PCT_FMT
        for c in range(1, len(col_spec) + 1):
            ws.cell(row=total_row, column=c).fill = total_fill
        ws.cell(row=total_row, column=col_idx).font = bold_font

    ws.cell(row=total_row, column=1).fill = total_fill
    ws.cell(row=total_row, column=1).font = bold_font

    ws.freeze_panes = ws.cell(row=DATA_START, column=2)

    last_col_letter = ws.cell(row=1, column=len(col_spec)).column_letter
    ws.auto_filter.ref = f"A3:{last_col_letter}3"


# ── post-write validation ─────────────────────────────────────────────────────

def _validate_post_write(
    wb_path: Path,
    rows: list[dict],
    col_spec: list[tuple],
) -> list[dict]:
    try:
        import openpyxl
        wb = openpyxl.load_workbook(str(wb_path), data_only=True)
    except Exception as exc:
        return [{"check": "workbook_openable", "status": "FAIL", "detail": str(exc)}]

    checks = [{"check": "workbook_openable", "status": "PASS", "detail": ""}]

    if "Customer CON" not in wb.sheetnames:
        return checks + [{"check": "sheet_exists", "status": "FAIL",
                          "detail": "Sheet 'Customer CON' not found"}]
    checks.append({"check": "sheet_exists", "status": "PASS", "detail": ""})

    ws = wb["Customer CON"]
    DATA_START = 4
    written_data_rows = ws.max_row - DATA_START
    expected_data_rows = len(rows)
    checks.append({
        "check":  "row_count",
        "status": "PASS" if written_data_rows == expected_data_rows else "FAIL",
        "detail": f"written={written_data_rows} expected={expected_data_rows}",
    })

    non_blank_cust = sum(
        1 for r in range(DATA_START, DATA_START + written_data_rows)
        if ws.cell(row=r, column=1).value not in (None, "")
    )
    checks.append({
        "check":  "endcust_not_blank",
        "status": "PASS" if non_blank_cust == written_data_rows else "FAIL",
        "detail": f"{non_blank_cust}/{written_data_rows} non-blank",
    })

    numeric_sp = sum(
        1 for r in range(DATA_START, DATA_START + written_data_rows)
        if isinstance(ws.cell(row=r, column=2).value, (int, float))
        or ws.cell(row=r, column=2).value is None
    )
    checks.append({
        "check":  "sp_ext_usd_is_numeric",
        "status": "PASS" if numeric_sp == written_data_rows else "FAIL",
        "detail": f"{numeric_sp}/{written_data_rows} numeric or null",
    })

    return checks


# ── comparison with existing Excel ───────────────────────────────────────────

def _compare_with_existing_excel(
    rows: list[dict],
    existing_wb_path: Path,
    out_path: Path,
) -> int:
    try:
        import pandas as pd
    except ImportError:
        logger.warning("pandas not available — skipping comparison with existing Excel")
        return 0

    try:
        df_excel = pd.read_excel(existing_wb_path, sheet_name="Customer CON", header=None)
    except Exception as exc:
        logger.warning("Could not read existing Excel: %s", exc)
        return 0

    COL_MAP = {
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
    df_excel_data = df_excel.iloc[4:311, list(COL_MAP.keys())].copy()
    df_excel_data.columns = list(COL_MAP.values())
    df_excel_data = df_excel_data.dropna(subset=["end_cust"])
    df_excel_data = df_excel_data[
        df_excel_data["end_cust"].astype(str).str.strip() != ""
    ]
    for col in list(COL_MAP.values())[1:]:
        df_excel_data[col] = pd.to_numeric(df_excel_data[col], errors="coerce")
    df_excel_data["end_cust"] = df_excel_data["end_cust"].astype(str).str.upper().str.strip()

    mart_records = [
        {
            "end_cust":              str(r.get("end_cust") or "").upper().strip(),
            "mart_sp_ext_usd":       _safe_float(r.get("current_sp_ext_usd")),
            "mart_consol_sm_dollar": _safe_float(r.get("current_consol_sm_dollar")),
            "mart_dm_dollar":        _safe_float(r.get("current_dm_dollar")),
            "mart_consol_sm_pct":    _safe_float(r.get("current_consol_sm_pct")),
            "mart_dm_pct":           _safe_float(r.get("current_dm_pct")),
            "mart_mix":              _safe_float(r.get("mix")),
            "mart_vol":              _safe_float(r.get("vol")),
            "mart_total":            _safe_float(r.get("total")),
        }
        for r in rows
    ]
    df_mart = pd.DataFrame(mart_records)

    merged = df_excel_data.merge(df_mart, on="end_cust", how="outer")

    field_pairs = [
        ("excel_sp_ext_usd",       "mart_sp_ext_usd",       _DOLLAR_TOL),
        ("excel_consol_sm_dollar", "mart_consol_sm_dollar",  _DOLLAR_TOL),
        ("excel_dm_dollar",        "mart_dm_dollar",         _DOLLAR_TOL),
        ("excel_consol_sm_pct",    "mart_consol_sm_pct",     _PCT_TOL),
        ("excel_dm_pct",           "mart_dm_pct",            _PCT_TOL),
        ("excel_mix",              "mart_mix",               _PCT_TOL),
        ("excel_vol",              "mart_vol",               _PCT_TOL),
        ("excel_total",            "mart_total",             _PCT_TOL),
    ]

    diff_rows = []
    for excel_col, mart_col, tol in field_pairs:
        for _, row in merged.iterrows():
            excel_val = _safe_float(row.get(excel_col))
            mart_val  = _safe_float(row.get(mart_col))
            if excel_val is None and mart_val is None:
                continue
            diff = (mart_val or 0.0) - (excel_val or 0.0)
            diff_rows.append({
                "end_cust":             row["end_cust"],
                "field_name":           mart_col,
                "generated_value":      mart_val,
                "existing_excel_value": excel_val,
                "difference":           diff,
                "absolute_difference":  abs(diff),
                "status":               "PASS" if abs(diff) <= tol else "FAIL",
            })

    fail_count = sum(1 for r in diff_rows if r["status"] == "FAIL")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if diff_rows:
        fields = list(diff_rows[0].keys())
        with open(out_path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fields)
            writer.writeheader()
            writer.writerows(diff_rows)
    return fail_count


# ── CSV helpers ───────────────────────────────────────────────────────────────

def _write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


# ── main entry point ──────────────────────────────────────────────────────────

def generate_customer_con(
    month: str,
    config: dict,
    reporting_db_path=None,
) -> str:
    """
    Generate the Customer CON Excel report for *month*.

    Parameters
    ----------
    month             : YYYY-MM reporting month, e.g. "2026-04"
    config            : pipeline config dict from load_settings() / PipelineConfig.to_dict()
    reporting_db_path : path to reporting.db; defaults to config["paths"]["reporting_db"]
                        or "data/reporting/reporting.db"

    Returns
    -------
    Path to the generated workbook as a string.

    Raises
    ------
    RuntimeError        if pre-write validation FAILs for dollar tie-out.
    FileNotFoundError   if reporting.db is missing.
    """
    from openpyxl import Workbook

    year, month_num = month.split("-")
    yyyymm_int = int(year) * 100 + int(month_num)
    yyyymm_str = year + month_num  # "202604" — matches finalized_yyyymm VARCHAR

    output_dir = Path(config.get("paths", {}).get("output_version_dir",
                      f"output/{year}/{month_num}/v1"))
    output_dir.mkdir(parents=True, exist_ok=True)
    run_version = config.get("run_version", 1)
    wb_filename = f"customer_con_{year}_{month_num}_v{run_version}.xlsx"
    wb_path = output_dir / wb_filename

    validation_dir = Path("data") / "validation" / year / month_num
    validation_dir.mkdir(parents=True, exist_ok=True)

    print(f"  [customer_con] Month: {month}  output: {wb_path}")
    logger.info("generate_customer_con: month=%s output=%s", month, wb_path)

    if reporting_db_path is None:
        reporting_db_path = config.get("paths", {}).get(
            "reporting_db", "data/reporting/reporting.db"
        )

    con = _open_reporting_db(str(reporting_db_path))
    try:
        print("  [customer_con] Reading CON data from all_revenue...")
        rows, months = _read_mart(con, yyyymm_str)
        hist_count = max(len(months) - 1, 0)
        print(f"  [customer_con] mart rows: {len(rows)}  window: {months[0]}..{months[-1]} ({hist_count} prior month(s))")

        if not rows:
            logger.warning("generate_customer_con: no CON rows for %s", month)

        # Build yyyymm_values dict — current + m1..m{hist_count} — for header rows.
        yyyymm_values: dict = {"current": yyyymm_int}
        for i, mm in enumerate(months[1:], start=1):
            yyyymm_values[f"m{i}"] = int(mm)

        print("  [customer_con] Running pre-write validation...")
        source_totals = _read_source_totals(con, yyyymm_str)
        pre_checks = _validate_pre_write(rows, source_totals)
        _write_csv(validation_dir / "customer_con_pre_write_validation.csv", pre_checks)

        failed = [c for c in pre_checks if c["status"] == "FAIL"]
        if failed:
            msgs = [f"  {c['check']}: diff={c.get('difference')}" for c in failed]
            raise RuntimeError(
                f"Customer CON pre-write validation FAILED for {month}:\n"
                + "\n".join(msgs)
                + f"\nPre-write CSV: {validation_dir}/customer_con_pre_write_validation.csv"
            )
        print("  [customer_con] Pre-write validation: all PASS")

        col_spec = _build_col_spec(hist_count)

        print("  [customer_con] Writing Excel...")
        wb = Workbook()
        ws = wb.active
        ws.title = "Customer CON"

        _write_sheet(ws, rows, col_spec, yyyymm_values)

        wb.save(str(wb_path))
        print(f"  [customer_con] Saved: {wb_path}")
        logger.info("generate_customer_con: saved %s (%d rows)", wb_path, len(rows))

        print("  [customer_con] Running post-write validation...")
        post_checks = _validate_post_write(wb_path, rows, col_spec)
        _write_csv(validation_dir / "customer_con_excel_write_validation.csv", post_checks)
        post_fails = [c for c in post_checks if c["status"] == "FAIL"]
        if post_fails:
            for c in post_fails:
                logger.warning("Post-write check FAIL: %s — %s", c["check"], c.get("detail"))
            print(f"  [customer_con] WARNING: {len(post_fails)} post-write check(s) failed — see CSV")
        else:
            print("  [customer_con] Post-write validation: all PASS")

        _try_compare_with_existing(rows, month, year, month_num, validation_dir)

    finally:
        con.close()

    return str(wb_path)


def _try_compare_with_existing(
    rows: list[dict],
    month: str,
    year: str,
    month_num: str,
    validation_dir: Path,
) -> None:
    temp_dir = Path("temp")
    if not temp_dir.exists():
        return

    label = _yyyymm_to_label(int(year) * 100 + int(month_num))
    candidates = [
        temp_dir / f"56. SM_DM {label}.xlsx",
        temp_dir / f"SM_DM {label}.xlsx",
    ] + list(temp_dir.glob("*.xlsx"))

    existing = next((p for p in candidates if p.exists()), None)
    if existing is None:
        return

    print(f"  [customer_con] Comparing with existing workbook: {existing.name}")
    diff_path = validation_dir / "customer_con_generated_vs_existing_excel_diff.csv"
    fail_count = _compare_with_existing_excel(rows, existing, diff_path)
    total = len(rows) * 8
    print(f"  [customer_con] vs-existing diff: {total - fail_count}/{total} PASS, "
          f"{fail_count} FAIL -- {diff_path.name}")
    logger.info("generate_customer_con: vs-existing diff written %s (%d FAIL)", diff_path, fail_count)


# ── standalone entry point ────────────────────────────────────────────────────

def _standalone_config(month: str) -> dict:
    year, month_num = month.split("-")
    return {
        "month":        month,
        "run_version":  1,
        "paths": {
            "output_version_dir": f"output/{year}/{month_num}/v1",
            "reporting_db":       "data/reporting/reporting.db",
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate Customer CON Excel report from reporting.db."
    )
    parser.add_argument("--month",  default="2026-04", help="Report month YYYY-MM")
    parser.add_argument("--config", default=None,      help="Path to settings.yaml (optional)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")

    if args.config:
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
            from src.config import load_config_from_yaml
            cfg = load_config_from_yaml(args.config).to_dict()
        except Exception as exc:
            print(f"Could not load config: {exc}", file=sys.stderr)
            return 1
    else:
        cfg = _standalone_config(args.month)

    try:
        out = generate_customer_con(args.month, cfg)
    except (FileNotFoundError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(f"Done. Workbook: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
