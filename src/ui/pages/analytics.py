"""Page 7 — Analytics.

Cross-period YTD KPIs + MTD trend + OEM donut. Uses the selected period
from the top bar (treated as the "as-of" month).
"""
from __future__ import annotations

import streamlit as st

from src import warehouse
from src.ui.components import (
    compact_money,
    format_period_short,
    kpi_card,
    page_title,
    section_title,
)
from src.ui.services.page_helpers import (
    page_setup,
    require_period,
)


def _year_of(period: str) -> str:
    return period.split("-")[0]


def _prior_year(period: str) -> str:
    y, m = period.split("-")
    return f"{int(y) - 1:04d}-{m}"


def _ytd_sum(conn, col: str, table: str, year: str, period_col: str = "report_period") -> float:
    res = conn.execute(
        f"SELECT COALESCE(SUM({col}), 0) FROM {table} "
        f" WHERE {period_col} BETWEEN ? AND ? ",
        [f"{year}-01", year + "-12"],
    ).fetchone()[0]
    return float(res or 0.0)


def _kpis(period: str) -> dict:
    year = _year_of(period)
    py_year = _year_of(_prior_year(period))
    with warehouse.connect(read_only=True) as conn:
        rev_ytd = _ytd_sum(conn, "ext_inv_val", "fact_revenue_adjusted", year)
        rev_py  = _ytd_sum(conn, "ext_inv_val", "fact_revenue_adjusted", py_year)
        gm_ytd  = _ytd_sum(conn, "ext_gm",      "fact_revenue_adjusted", year)
        gm_py   = _ytd_sum(conn, "ext_gm",      "fact_revenue_adjusted", py_year)
        backlog = float(conn.execute(
            "SELECT COALESCE(SUM(ext_backlog_val_usd), 0) FROM fact_backlog "
            " WHERE report_period = ?", [period],
        ).fetchone()[0] or 0)
        # MissShip Impact YTD: deferred revenue tied to misship invoices for the year
        miss = float(conn.execute(
            "SELECT COALESCE(SUM(r.ext_inv_val), 0) "
            "  FROM fact_misship_ledger l "
            "  JOIN fact_revenue r "
            "    ON r.invoice_number = l.invoice_number "
            "   AND r.report_period  = l.origin_period "
            " WHERE l.origin_period BETWEEN ? AND ?",
            [f"{year}-01", year + "-12"],
        ).fetchone()[0] or 0)
    return {
        "rev_ytd":  rev_ytd, "rev_py": rev_py,
        "gm_ytd":   gm_ytd,  "gm_py":  gm_py,
        "backlog":  backlog,
        "missship_ytd": miss,
    }


def _trend_data(period: str):
    year = _year_of(period)
    with warehouse.connect(read_only=True) as conn:
        df = conn.execute(
            "SELECT inv_yyyymm, SUM(ext_inv_val) AS revenue "
            "  FROM fact_revenue_adjusted "
            " WHERE report_period BETWEEN ? AND ? "
            "   AND inv_yyyymm BETWEEN ? AND ? "
            " GROUP BY inv_yyyymm ORDER BY inv_yyyymm",
            [f"{year}-01", year + "-12", f"{year}-01", year + "-12"],
        ).pl()
    return df


def _oem_donut(period: str):
    with warehouse.connect(read_only=True) as conn:
        df = conn.execute(
            "SELECT COALESCE(NULLIF(oem_re, ''), 'Unknown') AS oem, "
            "       SUM(ext_inv_val) AS revenue "
            "  FROM fact_revenue_adjusted WHERE report_period = ? "
            " GROUP BY 1 ORDER BY revenue DESC LIMIT 10",
            [period],
        ).pl()
    return df


def _pct_delta(current: float, prior: float) -> tuple[str, bool] | None:
    if not prior:
        return None
    pct = (current - prior) / prior * 100.0
    return (f"{'+' if pct >= 0 else ''}{pct:.1f}% vs LY", pct >= 0)


def render() -> None:
    page_setup()
    period = require_period()
    if not period:
        return

    section_title("7. Analytics", lead=f"As-of {format_period_short(period)}")

    try:
        kpis = _kpis(period)
    except Exception as exc:
        st.error(f"Could not compute KPIs: {exc}")
        return

    rev_d = _pct_delta(kpis["rev_ytd"], kpis["rev_py"])
    gm_d  = _pct_delta(kpis["gm_ytd"],  kpis["gm_py"])

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        kpi_card("Total Revenue (YTD)", compact_money(kpis["rev_ytd"]),
                 delta=(rev_d[0] if rev_d else None),
                 delta_positive=(rev_d[1] if rev_d else None),
                 accent=True)
    with c2:
        kpi_card("Gross Profit (YTD)", compact_money(kpis["gm_ytd"]),
                 delta=(gm_d[0] if gm_d else None),
                 delta_positive=(gm_d[1] if gm_d else None))
    with c3:
        kpi_card("Backlog (period)", compact_money(kpis["backlog"]))
    with c4:
        kpi_card("MissShip Impact (YTD)", compact_money(kpis["missship_ytd"]))

    left, right = st.columns(2)

    with left:
        section_title("Revenue Trend (MTD)")
        try:
            df = _trend_data(period)
        except Exception as exc:
            st.warning(f"Trend query failed: {exc}")
            df = None
        if df is None or df.is_empty():
            st.caption("No data for the selected year.")
        else:
            st.line_chart(df, x="inv_yyyymm", y="revenue")

    with right:
        section_title("Revenue by OEM (MTD)")
        try:
            df = _oem_donut(period)
        except Exception as exc:
            st.warning(f"OEM query failed: {exc}")
            df = None
        if df is None or df.is_empty():
            st.caption("No revenue rows for this period.")
        else:
            try:
                import plotly.express as px
                fig = px.pie(df, values="revenue", names="oem", hole=0.55)
                fig.update_layout(margin=dict(l=10, r=10, t=20, b=20),
                                  legend=dict(orientation="v"),
                                  height=320)
                st.plotly_chart(fig, use_container_width=True)
            except ImportError:
                # Plotly is optional; fall back to a bar chart.
                st.bar_chart(df, x="oem", y="revenue")

    st.write("")
    st.button("View Full Analytics Dashboard", disabled=True,
              use_container_width=True, key="al_full_btn",
              help="Expanded analytics workspace coming soon.")


render()
