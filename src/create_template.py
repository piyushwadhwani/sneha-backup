from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.worksheet.table import Table, TableStyleInfo

if __package__ in {None, ""}:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from src.config_loader import load_settings
else:
    from .config_loader import load_settings


HEADER_FILL = PatternFill("solid", fgColor="1F4E79")
HEADER_FONT = Font(bold=True, color="FFFFFF", size=11)
TITLE_FONT = Font(bold=True, color="1F4E79", size=18)
ALT_FILL = PatternFill("solid", fgColor="F0F7FF")
CURRENCY_FMT = "#,##0.00"
DATE_FMT = "YYYY-MM-DD"


def _configure_cover_sheet(ws, config: dict) -> None:
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 110

    ws["B2"] = config["title"]
    ws["B2"].font = TITLE_FONT

    ws["B3"] = "[REPORT_MONTH]"
    ws["B3"].font = Font(bold=False, color="1F4E79", size=14)

    ws["B4"] = config["company"]
    ws["B4"].font = Font(bold=False, color="808080", size=12)

    ws["B5"] = "Generated: [GENERATED_AT]"
    ws["B6"] = "Run version: [RUN_VERSION]"
    ws["B7"] = "Pipeline: Financial Reporting Automation v1.0"

    bg_fill = PatternFill("solid", fgColor="EBF3FB")
    for row in ws.iter_rows(min_row=2, max_row=8, min_col=2, max_col=7):
        for cell in row:
            cell.fill = bg_fill

    ws.row_dimensions[2].height = 36
    for row_index in range(3, 8):
        ws.row_dimensions[row_index].height = 24


def _configure_data_sheet(
    wb: Workbook,
    name: str,
    headers: list[str],
    widths: list[float],
    table_name: str | None = None,
) -> None:
    ws = wb.create_sheet(title=name)

    for col_index, header in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_index, value=header)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        ws.column_dimensions[cell.column_letter].width = widths[col_index - 1]

    ws.freeze_panes = "A2"

    if table_name:
        # Create a starter table range so the template carries the requested style.
        end_col_letter = ws.cell(row=1, column=len(headers)).column_letter
        table = Table(displayName=table_name, ref=f"A1:{end_col_letter}2")
        table.tableStyleInfo = TableStyleInfo(
            name="TableStyleMedium9",
            showFirstColumn=False,
            showLastColumn=False,
            showRowStripes=True,
            showColumnStripes=False,
        )
        ws.add_table(table)


def create_template(config: dict) -> Path:
    template_version = str(config["template_version"])
    template_dir = Path("templates") / f"v{template_version}"
    template_dir.mkdir(parents=True, exist_ok=True)

    template_path = template_dir / "financial_report_template.xlsx"

    wb = Workbook()
    cover = wb.active
    cover.title = "Cover"
    _configure_cover_sheet(cover, config)

    _configure_data_sheet(
        wb,
        "Revenue Summary",
        [
            "Month",
            "Customer Region",
            "Customer Segment",
            "Product Family",
            "Product Line",
            "Revenue (USD)",
            "Revenue (Reporting CCY)",
            "Quantity",
            "Orders",
            "Avg Order Value",
        ],
        [12, 18, 18, 18, 18, 16, 20, 12, 10, 16],
        table_name="RevenueSummaryTable",
    )

    _configure_data_sheet(
        wb,
        "Revenue by Customer",
        [
            "Customer Name",
            "Segment",
            "Region",
            "Revenue (USD)",
            "% of Total",
            "Orders",
            "Avg Value",
        ],
        [25, 15, 18, 16, 12, 10, 14],
    )

    _configure_data_sheet(
        wb,
        "Revenue by Product",
        ["Product Family", "Product Line", "Revenue (USD)", "Quantity", "Avg Unit Revenue"],
        [18, 20, 16, 12, 16],
    )

    _configure_data_sheet(
        wb,
        "Order Backlog",
        ["Customer", "Item", "Site", "Order Value", "Quantity", "Expected Ship", "Age (Days)"],
        [22, 20, 16, 14, 10, 14, 12],
    )

    _configure_data_sheet(
        wb,
        "GL Summary",
        ["Category", "Subcategory", "Reporting Line", "Total Debit", "Total Credit", "Net Amount"],
        [18, 22, 22, 14, 14, 14],
    )

    _configure_data_sheet(
        wb,
        "YTD Revenue",
        ["Month", "Monthly Revenue", "Cumulative Revenue", "Orders"],
        [12, 18, 20, 10],
    )

    _configure_data_sheet(
        wb,
        "YTD by Customer",
        ["Customer Name", "Segment", "Region", "YTD Revenue", "YTD Orders", "Months Active"],
        [25, 15, 18, 16, 12, 14],
    )

    _configure_data_sheet(
        wb,
        "Data Quality Log",
        ["Check", "Status", "Detail", "Timestamp"],
        [30, 10, 50, 20],
    )

    wb.active = wb.index(wb["Cover"])
    wb.save(template_path)

    print(f"Template created: {template_path}")
    return template_path


def main() -> int:
    config = load_settings()
    create_template(config)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
