"""Backlog Aging — backlog bucketed by months-to-due."""
from __future__ import annotations

from src.reports.base import (
    Category, ExcelCol, ExcelSchema, Report, ReportParam,
)
from src.reports.registry import register_report


@register_report
class BacklogAging(Report):
    id = "backlog_aging"
    name = "Backlog Aging"
    category = Category.BACKLOG
    description = (
        "Open backlog bucketed by months between the report period and "
        "the due_yyyymm."
    )
    sqlmesh_model = "main.report_backlog_aging"
    parameters = [
        ReportParam(name="period", type="period", required=True,
                    label="Period"),
    ]
    excel_schema = ExcelSchema(
        sheet_name="Backlog Aging",
        columns=[
            ExcelCol("Period",         "report_period",     width=12),
            ExcelCol("Aging Bucket",   "aging_bucket",      width=18),
            ExcelCol("End Customer",   "end_cust",          width=24),
            ExcelCol("Item Group",     "item_group",        width=14),
            ExcelCol("Lines",          "line_count",        width=10,
                     fmt="#,##0"),
            ExcelCol("Backlog Qty",    "backlog_qty",       width=14,
                     fmt="#,##0"),
            ExcelCol("Backlog USD",    "backlog_val_usd",   width=16,
                     fmt="$#,##0.00",
                     conditional={"type": "color_scale"}),
        ],
    )
