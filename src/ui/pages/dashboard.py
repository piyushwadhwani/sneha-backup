"""Dashboard — warehouse-wide overview.

Reads control_period + fact_revenue counts from data/warehouse.duckdb and
renders KPI cards + a per-period status table. Read-only.
"""
from __future__ import annotations

from typing import Any

import streamlit as st

from src import warehouse
from src.ui.components import (
    PALETTE,
    compact_int,
    compact_money,
    kpi_card,
    status_pill,
)


def render(config: dict[str, Any] | None = None) -> None:
    # Page header (matches Period Operations sizing)
    st.markdown(
        f'<div style="font-size:1.35rem;font-weight:600;color:#111827;'
        f'margin-bottom:6px">Dashboard</div>',
        unsafe_allow_html=True,
    )

    try:
        with warehouse.connect(read_only=True) as conn:
            periods = conn.execute(
                "SELECT report_period, status, finalized_at, control_total_revenue "
                "FROM control_period ORDER BY report_period DESC"
            ).fetchall()
            total_rev_rows = conn.execute(
                "SELECT COUNT(*) FROM fact_revenue"
            ).fetchone()[0]
            total_adj_rows = conn.execute(
                "SELECT COUNT(*) FROM fact_revenue_adjusted"
            ).fetchone()[0]
            total_ledger = conn.execute(
                "SELECT COUNT(*) FROM fact_misship_ledger"
            ).fetchone()[0]
    except Exception as exc:
        st.error(f"Could not open warehouse: {exc}")
        return

    # Aggregates
    total_control = sum(float(p[3] or 0.0) for p in periods)
    n_final = sum(1 for p in periods if p[1] == "FINAL")
    n_draft = sum(1 for p in periods if p[1] == "DRAFT")
    n_empty = sum(1 for p in periods if p[1] == "EMPTY")

    # KPI row
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        kpi_card(
            "Periods known",
            len(periods),
            delta=f"{n_final} FINAL · {n_draft} DRAFT · {n_empty} EMPTY",
            accent=PALETTE["primary"],
        )
    with c2:
        kpi_card("Revenue rows",           compact_int(total_rev_rows))
    with c3:
        kpi_card("Adjusted rows",          compact_int(total_adj_rows))
    with c4:
        kpi_card("Misship ledger rows",    compact_int(total_ledger))

    # Optional second row of $ aggregate
    if total_control:
        c5, _, _, _ = st.columns(4)
        with c5:
            kpi_card("Total control revenue", compact_money(total_control))

    st.markdown('<div style="height:8px"></div>', unsafe_allow_html=True)

    # Per-period table — uses status pill rendering inline via HTML column
    st.markdown(
        f'<div style="font-weight:600;color:#111827;margin-bottom:6px">'
        f'Periods</div>',
        unsafe_allow_html=True,
    )
    if not periods:
        st.info("No periods loaded yet. Go to **Period Operations** to add one.")
        return

    # Build a compact HTML table so the status pill stays consistent visually.
    rows_html = []
    for p in periods:
        period, status, finalized_at, control = p
        pill = status_pill(status)
        when = str(finalized_at)[:19] if finalized_at else "—"
        money = compact_money(float(control or 0.0)) if control else "—"
        rows_html.append(
            f"<tr>"
            f"<td style='padding:8px 12px;border-bottom:1px solid "
            f"{PALETTE['gray_border']};font-family:ui-monospace,monospace;"
            f"font-size:0.88rem'>{period}</td>"
            f"<td style='padding:8px 12px;border-bottom:1px solid "
            f"{PALETTE['gray_border']}'>{pill}</td>"
            f"<td style='padding:8px 12px;border-bottom:1px solid "
            f"{PALETTE['gray_border']};color:{PALETTE['gray_text']};"
            f"font-size:0.88rem'>{when}</td>"
            f"<td style='padding:8px 12px;border-bottom:1px solid "
            f"{PALETTE['gray_border']};text-align:right;font-weight:500'>"
            f"{money}</td>"
            f"</tr>"
        )
    table_html = (
        f"<table style='width:100%;border-collapse:collapse;background:"
        f"{PALETTE['white']};border:1px solid {PALETTE['gray_border']};"
        f"border-radius:8px;overflow:hidden'>"
        f"<thead><tr style='background:{PALETTE['gray_bg']}'>"
        f"<th style='text-align:left;padding:8px 12px;font-size:0.78rem;"
        f"color:{PALETTE['gray_text']};text-transform:uppercase;"
        f"letter-spacing:0.04em'>Period</th>"
        f"<th style='text-align:left;padding:8px 12px;font-size:0.78rem;"
        f"color:{PALETTE['gray_text']};text-transform:uppercase;"
        f"letter-spacing:0.04em'>Status</th>"
        f"<th style='text-align:left;padding:8px 12px;font-size:0.78rem;"
        f"color:{PALETTE['gray_text']};text-transform:uppercase;"
        f"letter-spacing:0.04em'>Finalized at</th>"
        f"<th style='text-align:right;padding:8px 12px;font-size:0.78rem;"
        f"color:{PALETTE['gray_text']};text-transform:uppercase;"
        f"letter-spacing:0.04em'>Control total</th>"
        f"</tr></thead>"
        f"<tbody>{''.join(rows_html)}</tbody>"
        f"</table>"
    )
    st.markdown(table_html, unsafe_allow_html=True)
