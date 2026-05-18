"""GL Summary — per-period GL roll-up by account."""
from __future__ import annotations

from src.reports.base import (
    Category, ExcelCol, ExcelSchema, Report, ReportParam,
)
from src.reports.registry import register_report


@register_report
class GLSummary(Report):
    id = "gl_summary"
    name = "GL Summary"
    category = Category.GL
    description = (
        "GL net activity by account, sorted by absolute net amount."
    )
    sqlmesh_model = "main.report_gl_summary"
    parameters = [
        ReportParam(name="period", type="period", required=True,
                    label="Period"),
    ]
    excel_schema = ExcelSchema(
        sheet_name="GL Summary",
        columns=[
            ExcelCol("Period",       "report_period",  width=12),
            ExcelCol("Account",      "account_code",   width=14),
            ExcelCol("Description",  "description",    width=36),
            ExcelCol("Journal Type", "journal_type",   width=14),
            ExcelCol("Lines",        "line_count",     width=10,
                     fmt="#,##0"),
            ExcelCol("Debit",        "debit_total",    width=16,
                     fmt="$#,##0.00"),
            ExcelCol("Credit",       "credit_total",   width=16,
                     fmt="$#,##0.00"),
            ExcelCol("Net",          "net_amount",     width=16,
                     fmt="$#,##0.00",
                     conditional={"type": "color_scale"}),
        ],
    )
