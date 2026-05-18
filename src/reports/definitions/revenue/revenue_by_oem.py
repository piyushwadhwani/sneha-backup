"""Revenue by OEM — per-period rollup with optional rollup row."""
from __future__ import annotations

import polars as pl

from src.reports.base import (
    Category, ExcelCol, ExcelSchema, Report, ReportParam,
)
from src.reports.registry import register_report


@register_report
class RevenueByOEM(Report):
    id = "revenue_by_oem"
    name = "Revenue by OEM"
    category = Category.REVENUE
    description = (
        "Revenue split by OEM × channel, with a per-OEM subtotal "
        "(channel='__ALL__') rollup row."
    )
    sqlmesh_model = "main.report_revenue_by_oem"
    parameters = [
        ReportParam(name="period", type="period", required=True,
                    label="Period"),
        ReportParam(name="include_rollup", type="bool", required=False,
                    default=True, label="Include OEM subtotal",
                    help="When true, append per-OEM rollup rows."),
    ]
    excel_schema = ExcelSchema(
        sheet_name="Revenue by OEM",
        columns=[
            ExcelCol("Period",      "report_period",  width=12),
            ExcelCol("OEM",         "oem_re",         width=20),
            ExcelCol("Channel",     "channel",        width=12),
            ExcelCol("Revenue USD", "revenue_usd",    width=16,
                     fmt="$#,##0.00"),
            ExcelCol("Margin USD",  "margin_usd",     width=16,
                     fmt="$#,##0.00"),
            ExcelCol("Lines",       "line_count",     width=10,
                     fmt="#,##0"),
        ],
    )

    def query(self, conn, params: dict) -> pl.DataFrame:
        period = params.get(self.period_param)
        include_rollup = bool(params.get("include_rollup", True))
        if include_rollup:
            return conn.execute(
                f"SELECT * FROM {self.sqlmesh_model} WHERE report_period = ? "
                "ORDER BY oem_re, channel",
                [period],
            ).pl()
        return conn.execute(
            f"SELECT * FROM {self.sqlmesh_model} "
            "WHERE report_period = ? AND channel <> '__ALL__' "
            "ORDER BY oem_re, channel",
            [period],
        ).pl()
