"""Period card — a compact tile showing one period at a glance.

Used to render the horizontal "period strip" on the Period Operations page.
A card shows the period name, status pill, row count, and control total.
Clicking the card calls ``st.rerun()`` after setting the session state key.
"""
from __future__ import annotations

from datetime import datetime

import streamlit as st

from .status_pill import status_pill
from .theme import PALETTE, compact_int, compact_money


_MONTH_NAMES = [
    "", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
]


def format_period_short(period: str) -> str:
    """Convert 'YYYY-MM' to e.g. 'Apr 2026'. Pass-through on parse failure."""
    try:
        y, m = period.split("-")
        return f"{_MONTH_NAMES[int(m)]} {y}"
    except Exception:
        return period


def period_card(
    period: str,
    status: str,
    revenue_rows: int,
    control_total: float,
    *,
    is_selected: bool,
    on_select_key: str,
) -> None:
    """Render a single period card inside the current Streamlit container.

    Renders TWO elements:
      1. A styled HTML preview block (status pill + KPIs).
      2. A small Streamlit button to actually select the period (Streamlit
         can't wire onClick into raw HTML, so a button sits below the tile).

    Args:
        period: 'YYYY-MM'.
        status: one of EMPTY / DRAFT / FINAL.
        revenue_rows: count of fact_revenue rows in this period.
        control_total: control_period.control_total_revenue.
        is_selected: render with the accent border.
        on_select_key: unique streamlit key for the underlying button.
    """
    label = format_period_short(period)
    pill = status_pill(status)

    border = PALETTE["primary"] if is_selected else PALETTE["gray_border"]
    border_w = "2px" if is_selected else "1px"
    bg = PALETTE["primary_bg"] if is_selected else PALETTE["white"]

    rows_str = compact_int(revenue_rows) + " rows"
    money_str = compact_money(control_total) if control_total else "—"

    st.markdown(
        f"""
        <div style="
            background:{bg};
            border:{border_w} solid {border};
            border-radius:10px;
            padding:10px 12px;
            min-height:118px;
            margin-bottom:6px;
        ">
          <div style="font-weight:600;font-size:0.92rem;color:#111827;
                      margin-bottom:6px">{label}</div>
          <div style="margin-bottom:8px">{pill}</div>
          <div style="font-size:0.78rem;color:#6b7280">{rows_str}</div>
          <div style="font-size:0.88rem;color:#111827;font-weight:500;
                      margin-top:2px">{money_str}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    btn_label = "Selected" if is_selected else "Open"
    if st.button(
        btn_label,
        key=on_select_key,
        use_container_width=True,
        disabled=is_selected,
        type="secondary",
    ):
        st.session_state["period_ops_selected"] = period
        st.rerun()
