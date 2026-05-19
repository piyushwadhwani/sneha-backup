"""
generate_customer_con_revenue.py
--------------------------------
Combined Excel report: Customer CON + Curated Revenue as two sheets in one
workbook.  Produces  output/YYYY/MM/vN/customer_con_revenue_YYYY_MM_vN.xlsx.

Reuses the data-build + sheet-write helpers from generate_customer_con.py
(unchanged), and writes the curated_revenue sheet inline with openpyxl so
both sheets live in one Workbook (Polars' df.write_excel uses xlsxwriter,
which can't share a workbook with openpyxl).

The individual generate_customer_con / generate_curated_revenue writers are
still produced separately by the pipeline; this module is additive.

Public API
----------
generate_customer_con_revenue(month, config, reporting_db_path=None) -> str
"""
from __future__ import annotations

import logging
from pathlib import Path

from .generate_customer_con import (
    _build_col_spec,
    _open_reporting_db,
    _read_mart,
    _read_source_totals,
    _try_compare_with_existing,
    _validate_post_write,
    _validate_pre_write,
    _write_csv,
    _write_sheet,
)
from .generate_curated_revenue import (
    _build_column_formats,
    _build_column_widths,
    _read_curated_revenue,
)

logger = logging.getLogger(__name__)

_CON_SHEET = "Customer CON"
_REV_SHEET = "Curated Revenue"
_HEADER_FILL_COLOR = "D9E1F2"


def _write_curated_revenue_sheet(ws, df) -> None:
    """Write a Polars DataFrame to an openpyxl worksheet with the same
    formatting the standalone Polars writer applies: header fill, per-column
    number formats, per-column widths, frozen header, autofilter."""
    from openpyxl.styles import Alignment, Font, PatternFill

    columns = list(df.columns)
    if not columns:
        return

    col_formats = _build_column_formats(columns)
    col_widths = _build_column_widths(columns)

    bold = Font(bold=True)
    hdr_fill = PatternFill("solid", fgColor=_HEADER_FILL_COLOR)
    hdr_align = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for col_idx, name in enumerate(columns, start=1):
        cell = ws.cell(row=1, column=col_idx, value=name)
        cell.font = bold
        cell.fill = hdr_fill
        cell.alignment = hdr_align
        ws.column_dimensions[cell.column_letter].width = col_widths.get(name, 14)

    # Polars rows() yields tuples in column order — fast and avoids per-cell dict lookups.
    for row_offset, row in enumerate(df.rows(), start=2):
        for col_idx, (name, value) in enumerate(zip(columns, row), start=1):
            cell = ws.cell(row=row_offset, column=col_idx, value=value)
            fmt = col_formats.get(name)
            if fmt:
                cell.number_format = fmt

    ws.freeze_panes = "A2"
    last_col_letter = ws.cell(row=1, column=len(columns)).column_letter
    last_row = max(1, df.height + 1)
    ws.auto_filter.ref = f"A1:{last_col_letter}{last_row}"


def generate_customer_con_revenue(
    month: str,
    config: dict,
    reporting_db_path=None,
) -> str:
    """
    Generate the combined Customer CON + Curated Revenue Excel report.

    Parameters
    ----------
    month             : YYYY-MM reporting month
    config            : pipeline config dict
    reporting_db_path : path to reporting.db; defaults to
                        config["paths"]["reporting_db"] or
                        "data/reporting/reporting.db"

    Returns
    -------
    Path to the generated workbook as a string.

    Raises
    ------
    RuntimeError      if Customer CON pre-write validation FAILs (dollar tie-out).
    FileNotFoundError if reporting.db is missing.
    """
    from openpyxl import Workbook

    year, month_num = month.split("-")
    yyyymm_int = int(year) * 100 + int(month_num)
    yyyymm_str = year + month_num

    output_dir = Path(
        config.get("paths", {}).get(
            "output_version_dir", f"output/{year}/{month_num}/v1"
        )
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    run_version = config.get("run_version", 1)
    wb_filename = f"customer_con_revenue_{year}_{month_num}_v{run_version}.xlsx"
    wb_path = output_dir / wb_filename

    validation_dir = Path("data") / "validation" / year / month_num
    validation_dir.mkdir(parents=True, exist_ok=True)

    print(f"  [combined] Month: {month}  output: {wb_path}")
    logger.info("generate_customer_con_revenue: month=%s output=%s", month, wb_path)

    if reporting_db_path is None:
        reporting_db_path = config.get("paths", {}).get(
            "reporting_db", "data/reporting/reporting.db"
        )

    con = _open_reporting_db(str(reporting_db_path))
    try:
        # ── Customer CON data + pre-write validation ────────────────────────
        print("  [combined] Reading Customer CON data from all_revenue...")
        con_rows, months = _read_mart(con, yyyymm_str)
        hist_count = max(len(months) - 1, 0)
        print(
            f"  [combined] CON rows: {len(con_rows)}  "
            f"window: {months[0]}..{months[-1]} ({hist_count} prior month(s))"
        )

        yyyymm_values: dict = {"current": yyyymm_int}
        for i, mm in enumerate(months[1:], start=1):
            yyyymm_values[f"m{i}"] = int(mm)

        print("  [combined] Running Customer CON pre-write validation...")
        source_totals = _read_source_totals(con, yyyymm_str)
        pre_checks = _validate_pre_write(con_rows, source_totals)
        _write_csv(
            validation_dir / "customer_con_revenue_pre_write_validation.csv",
            pre_checks,
        )
        failed = [c for c in pre_checks if c["status"] == "FAIL"]
        if failed:
            msgs = [f"  {c['check']}: diff={c.get('difference')}" for c in failed]
            raise RuntimeError(
                f"Customer CON pre-write validation FAILED for {month}:\n"
                + "\n".join(msgs)
                + f"\nPre-write CSV: {validation_dir}/customer_con_revenue_pre_write_validation.csv"
            )
        print("  [combined] Customer CON pre-write validation: all PASS")

        col_spec = _build_col_spec(hist_count)

        # ── Curated Revenue data ────────────────────────────────────────────
        print("  [combined] Reading curated_revenue_ytd...")
        rev_df = _read_curated_revenue(con, yyyymm_str)
        print(
            f"  [combined] Curated Revenue rows: {len(rev_df):,}  "
            f"columns: {len(rev_df.columns)}"
        )

        # ── Write workbook ──────────────────────────────────────────────────
        print("  [combined] Writing Excel...")
        wb = Workbook()
        ws_con = wb.active
        ws_con.title = _CON_SHEET
        _write_sheet(ws_con, con_rows, col_spec, yyyymm_values)

        ws_rev = wb.create_sheet(_REV_SHEET)
        _write_curated_revenue_sheet(ws_rev, rev_df)

        wb.save(str(wb_path))
        print(f"  [combined] Saved: {wb_path}")
        logger.info(
            "generate_customer_con_revenue: saved %s (CON %d rows, Revenue %d rows)",
            wb_path, len(con_rows), len(rev_df),
        )

        # ── Customer CON post-write validation (sheet-by-name; works in
        #    multi-sheet workbooks unchanged) ────────────────────────────────
        print("  [combined] Running Customer CON post-write validation...")
        post_checks = _validate_post_write(wb_path, con_rows, col_spec)
        _write_csv(
            validation_dir / "customer_con_revenue_excel_write_validation.csv",
            post_checks,
        )
        post_fails = [c for c in post_checks if c["status"] == "FAIL"]
        if post_fails:
            for c in post_fails:
                logger.warning("Post-write check FAIL: %s — %s", c["check"], c.get("detail"))
            print(f"  [combined] WARNING: {len(post_fails)} post-write check(s) failed — see CSV")
        else:
            print("  [combined] Customer CON post-write validation: all PASS")

        _try_compare_with_existing(con_rows, month, year, month_num, validation_dir)

    finally:
        con.close()

    return str(wb_path)
