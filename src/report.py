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


def _config_for_month(month: str) -> dict:
    runtime_config = load_settings()
    year, month_num = month.split("-")
    run_version = int(runtime_config["run_version"])

    paths = dict(runtime_config["paths"])
    output_root = Path(paths["output_root"])
    readable_root = Path(paths["curated_readable_root"])

    paths["output_version_dir"] = str(output_root / year / month_num / f"v{run_version}")
    paths["readable_version_dir"] = str(readable_root / year / month_num / f"v{run_version}")

    runtime_config["month"] = month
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate monthly Excel financial report from exported CSV files.")
    parser.add_argument("--month", required=True, help="Month to report in YYYY-MM format.")
    args = parser.parse_args(argv)

    try:
        config = _config_for_month(args.month)
        export_result = _build_export_result_from_readable_dir(config)
        report_path = run_report(args.month, config, export_result)
    except (ConfigError, ValueError, FileNotFoundError) as exc:
        print(str(exc))
        return 1

    print(f"Report generated: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
