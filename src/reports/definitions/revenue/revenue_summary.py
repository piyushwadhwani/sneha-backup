"""Revenue Summary — per-period revenue rollup by customer / OEM / channel."""
from __future__ import annotations

from src.reports.base import (
    Category, ExcelCol, ExcelSchema, Report, ReportParam,
)
from src.reports.registry import register_report


@register_report
class RevenueSummary(Report):
    id = "revenue_summary"
    name = "Revenue Summary"
    category = Category.REVENUE
    description = (
        "Per-period revenue rollup by end customer, OEM, and channel."
    )
    sqlmesh_model = "main.report_revenue_summary"
    parameters = [
        ReportParam(name="period", type="period", required=True,
                    label="Period", help="YYYY-MM"),
    ]
    excel_schema = ExcelSchema(
        sheet_name="Revenue Summary",
        columns=[
            ExcelCol("Period",        "report_period",   width=12),
            ExcelCol("End Customer",  "end_cust",        width=24),
            ExcelCol("OEM",           "oem_re",          width=18),
            ExcelCol("Channel",       "channel",         width=12),
            ExcelCol("Lines",         "invoice_lines",   width=10,
                     fmt="#,##0"),
            ExcelCol("Invoices",      "invoices",        width=10,
                     fmt="#,##0"),
            ExcelCol("Qty",           "qty_invoiced",    width=12,
                     fmt="#,##0"),
            ExcelCol("Revenue USD",   "revenue_usd",     width=16,
                     fmt="$#,##0.00",
                     conditional={"type": "color_scale"}),
            ExcelCol("Margin USD",    "margin_usd",      width=16,
                     fmt="$#,##0.00"),
            ExcelCol("Margin %",      "margin_pct",      width=10,
                     fmt="0.0%"),
        ],
    )
