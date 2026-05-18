"""Fact Revenue Adjusted Export — full per-period dump of fact_revenue_adjusted."""
from __future__ import annotations

from src.reports.base import Category, ExcelSchema, Report, ReportParam
from src.reports.registry import register_report


@register_report
class FactRevenueAdjustedExport(Report):
    id = "fact_revenue_adjusted"
    name = "Fact Revenue Adjusted (Full Export)"
    category = Category.REVENUE
    description = (
        "Row-level export of main.fact_revenue_adjusted for the selected "
        "report_period -- every business and misship column, no aggregation."
    )
    sqlmesh_model = "main.report_fact_revenue_adjusted"
    parameters = [
        ReportParam(name="period", type="period", required=True,
                    label="Period", help="YYYY-MM"),
    ]
    excel_schema = ExcelSchema(sheet_name="Fact Revenue Adjusted")
