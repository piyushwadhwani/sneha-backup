from __future__ import annotations

import argparse
import shutil
from datetime import datetime
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill

if __package__ in {None, ""}:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from src.config_loader import ConfigError, load_settings
else:
    from .config_loader import ConfigError, load_settings


ALT_FILL = PatternFill("solid", fgColor="F0F7FF")
CURRENCY_FMT = "#,##0.00"
DATE_FMT = "YYYY-MM-DD"
PCT_FMT = "0.00%"


def _as_dict(export_result) -> dict:
    if isinstance(export_result, dict):
        return export_result

    result = {}
    for key in ["summary_files", "output_files", "transform_result", "warnings"]:
        if hasattr(export_result, key):
            result[key] = getattr(export_result, key)
    return result


def _replace_cover_placeholders(ws, report_month: str, generated_at: str, run_version: str) -> None:
    for row in ws.iter_rows(min_row=1, max_row=ws.max_row, min_col=1, max_col=ws.max_column):
        for cell in row:
            if not isinstance(cell.value, str):
                continue
            value = cell.value
            value = value.replace("[REPORT_MONTH]", report_month)
            value = value.replace("[GENERATED_AT]", generated_at)
            value = value.replace("[RUN_VERSION]", run_version)
            cell.value = value


def write_sheet_from_csv(
    ws,
    csv_path: str | Path | None,
    currency_cols: list[int] | None = None,
    pct_cols: list[int] | None = None,
    date_cols: list[int] | None = None,
) -> None:
    currency_cols = currency_cols or []
    pct_cols = pct_cols or []
    date_cols = date_cols or []

    if not csv_path or not Path(csv_path).exists():
        ws["A2"] = "Data not available for this run."
        return

    frame = pd.read_csv(csv_path)
    if frame.empty:
        ws["A2"] = "Data not available for this run."
        return

    for row_index, values in enumerate(frame.itertuples(index=False, name=None), start=2):
        for col_index, value in enumerate(values, start=1):
            cell = ws.cell(row=row_index, column=col_index, value=value)

            if row_index % 2 == 0:
                cell.fill = ALT_FILL

            if col_index in currency_cols and pd.notna(value):
                cell.number_format = CURRENCY_FMT
            elif col_index in pct_cols and pd.notna(value):
                cell.number_format = PCT_FMT
            elif col_index in date_cols and pd.notna(value):
                cell.number_format = DATE_FMT


def _last_data_row(ws, start_row: int = 2) -> int:
    for row in range(ws.max_row, start_row - 1, -1):
        has_value = any(ws.cell(row=row, column=col).value not in (None, "") for col in range(1, ws.max_column + 1))
        if has_value:
            return row
    return start_row - 1


def _add_total_row(ws, numeric_cols: list[int]) -> None:
    last = _last_data_row(ws)
    if last < 2:
        return

    if isinstance(ws.cell(row=2, column=1).value, str) and ws.cell(row=2, column=1).value.startswith("Data not available"):
        return

    total_row = last + 1
    ws.cell(row=total_row, column=1, value="TOTAL").font = Font(bold=True)

    for col_index in numeric_cols:
        col_letter = ws.cell(row=1, column=col_index).column_letter
        formula_cell = ws.cell(row=total_row, column=col_index)
        formula_cell.value = f"=SUM({col_letter}2:{col_letter}{last})"
        formula_cell.font = Font(bold=True)


def _warnings_from_export_result(export_result: dict) -> list[str]:
    warnings: list[str] = []

    direct = export_result.get("warnings")
    if isinstance(direct, list):
        warnings.extend(str(item) for item in direct)

    transform_result = export_result.get("transform_result")
    if transform_result is not None and hasattr(transform_result, "warnings"):
        transform_warnings = getattr(transform_result, "warnings")
        if isinstance(transform_warnings, list):
            warnings.extend(str(item) for item in transform_warnings)

    return warnings


def run_report(month, config, export_result) -> str:
    month_dt = datetime.strptime(month, "%Y-%m")
    year = month_dt.strftime("%Y")
    month_num = month_dt.strftime("%m")
    run_version = int(config["run_version"])

    project_root = Path(__file__).resolve().parent.parent
    template = project_root / f"templates/v{config['template_version']}/financial_report_template.xlsx"
    report_filename = f"financial_report_{year}_{month_num}_v{run_version}.xlsx"
    report_path = Path(config["paths"]["output_version_dir"]) / report_filename

    if not template.exists():
        raise FileNotFoundError(
            "Template not found. Generate it first with: python src/create_template.py "
            f"(expected: {template})"
        )

    report_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(template, report_path)

    wb = load_workbook(report_path, keep_vba=False)

    cover = wb["Cover"]
    _replace_cover_placeholders(
        cover,
        report_month=month_dt.strftime("%B %Y"),
        generated_at=datetime.now().strftime("%Y-%m-%d %H:%M"),
        run_version=f"v{run_version}",
    )

    export = _as_dict(export_result)
    summary_files = export.get("summary_files", {}) or {}
    output_files = export.get("output_files", {}) or {}

    sheet_to_csv = {
        "Revenue Summary": summary_files.get("revenue_by_customer"),
        "Revenue by Customer": summary_files.get("revenue_by_customer"),
        "Revenue by Product": summary_files.get("revenue_by_product"),
        "Order Backlog": ((output_files.get("curated_backlog") or {}).get("csv")),
        "GL Summary": summary_files.get("gl_summary"),
        "YTD Revenue": summary_files.get("ytd_revenue_by_month"),
        "YTD by Customer": summary_files.get("ytd_revenue_by_customer"),
    }

    write_sheet_from_csv(wb["Revenue Summary"], sheet_to_csv["Revenue Summary"], currency_cols=[6, 7, 10])
    write_sheet_from_csv(wb["Revenue by Customer"], sheet_to_csv["Revenue by Customer"], currency_cols=[4, 7], pct_cols=[5])
    write_sheet_from_csv(wb["Revenue by Product"], sheet_to_csv["Revenue by Product"], currency_cols=[3, 5])
    write_sheet_from_csv(wb["Order Backlog"], sheet_to_csv["Order Backlog"], currency_cols=[4], date_cols=[6])
    write_sheet_from_csv(wb["GL Summary"], sheet_to_csv["GL Summary"], currency_cols=[4, 5, 6])
    write_sheet_from_csv(wb["YTD Revenue"], sheet_to_csv["YTD Revenue"], currency_cols=[2, 3])
    write_sheet_from_csv(wb["YTD by Customer"], sheet_to_csv["YTD by Customer"], currency_cols=[4])

    _add_total_row(wb["Revenue Summary"], numeric_cols=[6, 7, 8, 9, 10])
    _add_total_row(wb["GL Summary"], numeric_cols=[4, 5, 6])

    dq_ws = wb["Data Quality Log"]
    warnings = _warnings_from_export_result(export)
    if warnings:
        now_text = datetime.now().strftime("%Y-%m-%d %H:%M")
        for row_index, warning in enumerate(warnings, start=2):
            dq_ws.cell(row=row_index, column=1, value="Transform Warning")
            dq_ws.cell(row=row_index, column=2, value="WARN")
            dq_ws.cell(row=row_index, column=3, value=warning)
            dq_ws.cell(row=row_index, column=4, value=now_text)
            if row_index % 2 == 0:
                for col_index in range(1, 5):
                    dq_ws.cell(row=row_index, column=col_index).fill = ALT_FILL

    wb.active = wb.index(wb["Cover"])
    wb.save(report_path)
    return str(report_path)


_VERSION_RE = __import__("re").compile(r"^v(\d+)$")


def _latest_existing_version(month_dir: Path) -> int | None:
    """Return the highest vN under month_dir that contains any csv/parquet."""
    if not month_dir.is_dir():
        return None
    best: int | None = None
    for vdir in month_dir.iterdir():
        if not vdir.is_dir():
            continue
        m = _VERSION_RE.fullmatch(vdir.name)
        if not m:
            continue
        # Accept any folder with at least one csv inside (curated_readable)
        # or at least one parquet (curated).
        has_data = any(vdir.glob("*.csv")) or any(vdir.glob("*.parquet"))
        if not has_data:
            continue
        n = int(m.group(1))
        if best is None or n > best:
            best = n
    return best


def _config_for_month(month: str, run_version: int | None = None) -> dict:
    """Build a runtime config rooted at *month*, optionally pinning a run version.

    When run_version is None, this picks the highest existing version under
    curated_readable_root for the month (so standalone report generation
    targets the data that's already on disk, not the next-to-be-written one).
    """
    runtime_config = load_settings()
    year, month_num = month.split("-")

    paths = dict(runtime_config["paths"])
    output_root = Path(paths["output_root"])
    readable_root = Path(paths["curated_readable_root"])

    if run_version is None:
        latest = _latest_existing_version(readable_root / year / month_num)
        run_version = latest if latest is not None else int(runtime_config["run_version"])

    paths["output_version_dir"] = str(output_root / year / month_num / f"v{run_version}")
    paths["readable_version_dir"] = str(readable_root / year / month_num / f"v{run_version}")

    runtime_config["month"] = month
    runtime_config["run_version"] = run_version
    runtime_config["paths"] = paths
    return runtime_config


def _build_export_result_from_readable_dir(config: dict) -> dict:
    readable_dir = Path(config["paths"]["readable_version_dir"])

    summaries_dir = readable_dir / "summaries"
    ytd_dir = readable_dir / "ytd_summaries"

    return {
        "summary_files": {
            "revenue_by_customer": str(summaries_dir / "revenue_by_customer.csv"),
            "revenue_by_product": str(summaries_dir / "revenue_by_product.csv"),
            "gl_summary": str(summaries_dir / "gl_summary.csv"),
            "ytd_revenue_by_month": str(ytd_dir / "ytd_revenue_by_month.csv"),
            "ytd_revenue_by_customer": str(ytd_dir / "ytd_revenue_by_customer.csv"),
        },
        "output_files": {
            "curated_backlog": {
                "csv": str(readable_dir / "curated_backlog.csv"),
            }
        },
    }


# ── reporting.db-sourced sheet enrichment ───────────────────────────────────

_TREND_SHEET_TITLE = "DB Trend"
_DB_YTD_REV_SHEET = "DB YTD Revenue"
_DB_YTD_CUST_SHEET = "DB YTD by Customer"
_DB_ITEM_COST_SHEET = "DB Item Cost Coverage"


def _df_to_sheet(ws, df, currency_cols: list[int] | None = None) -> None:
    """Write a pandas DataFrame to a worksheet starting at row 1 (header)."""
    currency_cols = currency_cols or []
    headers = list(df.columns)
    for col_index, name in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_index, value=str(name))
        cell.font = Font(bold=True)
    for row_index, row in enumerate(df.itertuples(index=False, name=None), start=2):
        for col_index, value in enumerate(row, start=1):
            cell = ws.cell(row=row_index, column=col_index, value=value)
            if row_index % 2 == 0:
                cell.fill = ALT_FILL
            if col_index in currency_cols and pd.notna(value):
                cell.number_format = CURRENCY_FMT


def _append_reporting_db_sheets(wb, month: str, config: dict) -> list[str]:
    """Add reporting.db-sourced sheets to *wb*. Returns list of sheet names added.

    The reporting DB is the cross-month source of truth (revenue + item cost).
    These sheets give the user a multi-month view that the per-month CSVs lack.
    """
    from src.reporting_db import query_reporting_db

    added: list[str] = []
    yyyymm = month.replace("-", "")

    def _add_sheet(title: str, sql: str, currency_cols: list[int] | None = None) -> None:
        try:
            df = query_reporting_db(sql, config)
        except Exception as exc:  # noqa: BLE001 — surface any DB problem on the sheet
            ws = wb.create_sheet(title)
            ws["A1"] = f"reporting.db query failed: {exc}"
            added.append(title)
            return
        if title in wb.sheetnames:
            del wb[title]
        ws = wb.create_sheet(title)
        if df.empty:
            ws["A1"] = "No data in reporting.db for this view."
        else:
            _df_to_sheet(ws, df, currency_cols=currency_cols)
        added.append(title)

    _add_sheet(
        _TREND_SHEET_TITLE,
        """
        SELECT finalized_yyyymm,
               COUNT(DISTINCT end_cust)                     AS distinct_customers,
               SUM(ext_inv_val)                             AS total_ext_inv_val,
               SUM(consol_sm_usd)                           AS total_consol_sm,
               SUM(dm_usd)                                  AS total_dm,
               SUM(qty_invoiced)                            AS total_qty,
               COUNT(*)                                     AS row_count
        FROM all_revenue
        GROUP BY finalized_yyyymm
        ORDER BY finalized_yyyymm
        """,
        currency_cols=[3, 4, 5],
    )

    ytd_start = config.get("paths", {}).get("ytd_start_month", f"{month[:4]}-01")
    ytd_start_yyyymm = ytd_start.replace("-", "")
    _add_sheet(
        _DB_YTD_REV_SHEET,
        f"""
        SELECT finalized_yyyymm,
               SUM(ext_inv_val)   AS total_ext_inv_val,
               SUM(consol_sm_usd) AS total_consol_sm
        FROM all_revenue
        WHERE finalized_yyyymm >= '{ytd_start_yyyymm}'
          AND finalized_yyyymm <= '{yyyymm}'
        GROUP BY finalized_yyyymm
        ORDER BY finalized_yyyymm
        """,
        currency_cols=[2, 3],
    )

    _add_sheet(
        _DB_YTD_CUST_SHEET,
        f"""
        SELECT end_cust, billto_cust_name_re, channel,
               SUM(ext_inv_val)   AS ytd_ext_inv_val,
               SUM(consol_sm_usd) AS ytd_consol_sm
        FROM all_revenue
        WHERE finalized_yyyymm >= '{ytd_start_yyyymm}'
          AND finalized_yyyymm <= '{yyyymm}'
        GROUP BY end_cust, billto_cust_name_re, channel
        ORDER BY ytd_ext_inv_val DESC
        LIMIT 200
        """,
        currency_cols=[4, 5],
    )

    _add_sheet(
        _DB_ITEM_COST_SHEET,
        """
        SELECT finalized_yyyymm,
               COUNT(*)                       AS rows,
               COUNT(DISTINCT item)           AS distinct_items,
               COUNT(DISTINCT site)           AS distinct_sites,
               COUNT(DISTINCT domain)         AS distinct_domains
        FROM all_item_cost
        GROUP BY finalized_yyyymm
        ORDER BY finalized_yyyymm
        """,
    )
    return added


AVAILABLE_REPORTS: tuple[str, ...] = ("financial", "customer_con", "curated_revenue")


def _generate_financial_report(month: str, config: dict) -> str:
    Path(config["paths"]["output_version_dir"]).mkdir(parents=True, exist_ok=True)
    export_result = _build_export_result_from_readable_dir(config)
    report_path = run_report(month, config, export_result)

    wb = load_workbook(report_path, keep_vba=False)
    added = _append_reporting_db_sheets(wb, month, config)
    wb.active = wb.index(wb["Cover"])
    wb.save(report_path)
    if added:
        print(f"  [report] Added reporting.db sheets: {', '.join(added)}")
    return report_path


def _generate_customer_con_report(month: str, config: dict) -> str:
    if __package__ in {None, ""}:
        from src.reports.generate_customer_con import generate_customer_con
    else:
        from .reports.generate_customer_con import generate_customer_con
    reporting_db_path = config.get("paths", {}).get("reporting_db", "data/reporting/reporting.db")
    return generate_customer_con(month, config, reporting_db_path)


def _generate_curated_revenue_report(month: str, config: dict) -> str:
    if __package__ in {None, ""}:
        from src.reports.generate_curated_revenue import generate_curated_revenue
    else:
        from .reports.generate_curated_revenue import generate_curated_revenue
    reporting_db_path = config.get("paths", {}).get("reporting_db", "data/reporting/reporting.db")
    return generate_curated_revenue(month, config, reporting_db_path)


def _generate_customer_con_revenue_report(month: str, config: dict) -> str:
    if __package__ in {None, ""}:
        from src.reports.generate_customer_con_revenue import generate_customer_con_revenue
    else:
        from .reports.generate_customer_con_revenue import generate_customer_con_revenue
    reporting_db_path = config.get("paths", {}).get("reporting_db", "data/reporting/reporting.db")
    return generate_customer_con_revenue(month, config, reporting_db_path)


_REPORT_DISPATCH = {
    "financial":             _generate_financial_report,
    "customer_con":          _generate_customer_con_report,
    "curated_revenue":       _generate_curated_revenue_report,
    "customer_con_revenue":  _generate_customer_con_revenue_report,
}


def run_excel_report(
    month: str,
    config: dict | None = None,
    refresh_db: bool = True,
    run_version: int | None = None,
    include: list[str] | None = None,
) -> str | dict[str, str]:
    """Generate one or more monthly Excel reports standalone (no full pipeline).

    Parameters
    ----------
    include : list of report keys to generate. Choices: 'financial',
        'customer_con', 'curated_revenue'. Defaults to ['financial'] for
        backwards compatibility with previous callers.

    When *include* has exactly one entry (default behavior), returns the path
    to that report as a string. With multiple entries, returns a dict mapping
    report key -> generated path (or error string prefixed with 'ERROR:').
    """
    config = _config_for_month(month, run_version=run_version)

    if include is None:
        include = ["financial"]
    unknown = [r for r in include if r not in _REPORT_DISPATCH]
    if unknown:
        raise ValueError(
            f"Unknown report(s): {unknown}. Choose from {list(_REPORT_DISPATCH)}."
        )

    if refresh_db:
        try:
            from src.reporting_db import build_reporting_db
            build_reporting_db(config, include_months=[month])
        except Exception as exc:  # noqa: BLE001
            print(f"  [report] reporting.db refresh failed: {exc}")

    results: dict[str, str] = {}
    for key in include:
        print(f"  [report] Generating '{key}'…")
        try:
            results[key] = _REPORT_DISPATCH[key](month, config)
            print(f"  [report] {key}: {results[key]}")
        except Exception as exc:  # noqa: BLE001 — surface per-report failures, continue
            err = f"ERROR: {type(exc).__name__}: {exc}"
            results[key] = err
            print(f"  [report] {key} FAILED — {err}")

    if len(include) == 1:
        only = results[include[0]]
        if only.startswith("ERROR:"):
            raise RuntimeError(only)
        return only
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate monthly Excel financial report from exported CSV files.")
    parser.add_argument("--month", required=True, help="Month to report in YYYY-MM format.")
    parser.add_argument("--version", type=int, default=None, help="Pin a specific run version (default: latest existing).")
    parser.add_argument("--no-db-refresh", action="store_true", help="Skip rebuilding reporting.db for this month.")
    parser.add_argument(
        "--include",
        action="append",
        choices=list(AVAILABLE_REPORTS),
        help="Which report(s) to generate. Repeatable; defaults to financial only.",
    )
    args = parser.parse_args(argv)

    try:
        result = run_excel_report(
            args.month,
            refresh_db=not args.no_db_refresh,
            run_version=args.version,
            include=args.include,
        )
    except (ConfigError, ValueError, FileNotFoundError) as exc:
        print(str(exc))
        return 1

    if isinstance(result, dict):
        print("Reports generated:")
        for key, path in result.items():
            print(f"  {key}: {path}")
        any_failed = any(str(p).startswith("ERROR:") for p in result.values())
        return 1 if any_failed else 0
    print(f"Report generated: {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
