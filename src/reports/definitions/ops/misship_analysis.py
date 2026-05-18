"""MissShip Analysis — deferred-out vs deferred-in per period."""
from __future__ import annotations

import polars as pl

from src.reports.base import (
    Category, ExcelCol, ExcelSchema, Report, ReportParam,
)
from src.reports.registry import register_report


@register_report
class MisshipAnalysis(Report):
    id = "misship_analysis"
    name = "MissShip Analysis"
    category = Category.OPERATIONS
    description = (
        "Invoices deferred OUT of and INTO each report period via the "
        "misship ledger, with revenue, margin, and qty impact."
    )
    sqlmesh_model = "main.report_misship_analysis"
    parameters = [
        ReportParam(name="period", type="period", required=True,
                    label="Period"),
        ReportParam(name="flow", type="enum", required=False,
                    default="all",
                    choices=["all", "deferred_out", "deferred_in"],
                    label="Flow",
                    help="Direction of the misship shift."),
    ]
    excel_schema = ExcelSchema(
        sheet_name="MissShip",
        columns=[
            ExcelCol("Period",         "report_period",       width=12),
            ExcelCol("Flow",           "flow",                width=14),
            ExcelCol("Invoice",        "invoice_number",      width=18),
            ExcelCol("Domain",         "domain",              width=12),
            ExcelCol("Origin Period",  "origin_period",       width=14),
            ExcelCol("Deferred To",    "deferred_to_period",  width=14),
            ExcelCol("Reason",         "reason",              width=20),
            ExcelCol("Notes",          "notes",               width=30),
            ExcelCol("Revenue USD",    "revenue_usd",         width=16,
                     fmt="$#,##0.00"),
            ExcelCol("Margin USD",     "margin_usd",          width=16,
                     fmt="$#,##0.00"),
            ExcelCol("Qty",            "qty_invoiced",        width=10,
                     fmt="#,##0"),
        ],
    )

    def query(self, conn, params: dict) -> pl.DataFrame:
        period = params.get(self.period_param)
        flow = params.get("flow") or "all"
        if flow == "all":
            sql = f"SELECT * FROM {self.sqlmesh_model} WHERE report_period = ?"
            return conn.execute(sql, [period]).pl()
        sql = (f"SELECT * FROM {self.sqlmesh_model} "
               "WHERE report_period = ? AND flow = ?")
        return conn.execute(sql, [period, flow]).pl()
