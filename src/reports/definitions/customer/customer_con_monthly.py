"""Customer CON Monthly — Phase 9 mart_customer_con_monthly per period."""
from __future__ import annotations

from src.reports.base import (
    Category, ExcelCol, ExcelSchema, Report, ReportParam,
)
from src.reports.registry import register_report


@register_report
class CustomerConMonthly(Report):
    id = "customer_con_monthly"
    name = "Customer CON Monthly"
    category = Category.CUSTOMER
    description = (
        "Item-group=CON monthly aggregates by end customer "
        "(SP$, Consol SM$, DM$)."
    )
    sqlmesh_model = "main.report_customer_con_monthly"
    parameters = [
        ReportParam(name="period", type="period", required=True,
                    label="Period"),
    ]
    excel_schema = ExcelSchema(
        sheet_name="Customer CON",
        columns=[
            ExcelCol("Period",       "report_period",     width=12),
            ExcelCol("Inv YYYYMM",   "inv_yyyymm",        width=10,
                     fmt="0"),
            ExcelCol("End Customer", "end_cust",          width=28),
            ExcelCol("Item Group",   "item_group",        width=12),
            ExcelCol("SP$ Ext",      "sp_ext_usd",        width=16,
                     fmt="$#,##0.00"),
            ExcelCol("Consol SM$",   "consol_sm_dollar",  width=16,
                     fmt="$#,##0.00"),
            ExcelCol("DM$",          "dm_dollar",         width=16,
                     fmt="$#,##0.00"),
            ExcelCol("Consol SM %",  "consol_sm_pct",     width=12,
                     fmt="0.0%"),
            ExcelCol("DM %",         "dm_pct",            width=10,
                     fmt="0.0%"),
        ],
    )
