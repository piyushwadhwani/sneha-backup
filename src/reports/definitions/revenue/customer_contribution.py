"""Customer Contribution — top-N customers with cumulative contribution %."""
from __future__ import annotations

import polars as pl

from src.reports.base import (
    Category, ExcelCol, ExcelSchema, Report, ReportParam,
)
from src.reports.registry import register_report


@register_report
class CustomerContribution(Report):
    id = "customer_contribution"
    name = "Customer Contribution"
    category = Category.REVENUE
    description = (
        "Top-N customers ranked by revenue, with cumulative share-of-period %."
    )
    sqlmesh_model = "main.report_customer_contribution"
    parameters = [
        ReportParam(name="period", type="period", required=True,
                    label="Period"),
        ReportParam(name="top_n", type="int", required=False, default=20,
                    label="Top N",
                    help="Limit to this many top-ranked customers."),
    ]
    excel_schema = ExcelSchema(
        sheet_name="Customer Contribution",
        columns=[
            ExcelCol("Period",            "report_period",        width=12),
            ExcelCol("Rank",              "revenue_rank",         width=8,
                     fmt="#,##0"),
            ExcelCol("End Customer",      "end_cust",             width=28),
            ExcelCol("OEM",               "oem_re",               width=18),
            ExcelCol("Channel",           "channel",              width=12),
            ExcelCol("Revenue USD",       "revenue_usd",          width=16,
                     fmt="$#,##0.00"),
            ExcelCol("Margin USD",        "margin_usd",           width=16,
                     fmt="$#,##0.00"),
            ExcelCol("Share %",           "share_of_period_pct",  width=10,
                     fmt="0.0%"),
            ExcelCol("Cumulative %",      "cumulative_share_pct", width=12,
                     fmt="0.0%",
                     conditional={"type": "color_scale"}),
        ],
    )

    def query(self, conn, params: dict) -> pl.DataFrame:
        # Default per-period filter + LIMIT top_n (SQL does the work).
        period = params.get(self.period_param)
        top_n = int(params.get("top_n") or 20)
        return conn.execute(
            f"SELECT * FROM {self.sqlmesh_model} "
            "WHERE report_period = ? AND revenue_rank <= ? "
            "ORDER BY revenue_rank",
            [period, top_n],
        ).pl()
