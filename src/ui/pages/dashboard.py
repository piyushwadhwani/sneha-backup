"""Dashboard — warehouse-wide overview.

Reads control_period + fact_revenue counts from data/warehouse.duckdb and
renders KPI cards. No reporting.db / curated / finalized folders are touched.
"""
from __future__ import annotations

from typing import Any

import streamlit as st

from src import warehouse


def render(config: dict[str, Any] | None = None) -> None:
    st.markdown("### Dashboard")
    st.caption("Warehouse-wide summary of all known reporting periods.")
    st.divider()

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

    # KPI cards
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Periods known", len(periods))
    c2.metric("Total fact_revenue rows", f"{total_rev_rows:,}")
    c3.metric("Total fact_revenue_adjusted rows", f"{total_adj_rows:,}")
    c4.metric("Misship ledger rows", f"{total_ledger:,}")

    st.divider()

    # Per-period status
    st.subheader("Periods")
    if not periods:
        st.info("No periods loaded yet. Go to **Period Operations** to add one.")
        return

    rows = [
        {
            "Period": p[0],
            "Status": p[1],
            "Finalized At": str(p[2])[:19] if p[2] else "",
            "Control Total Revenue": float(p[3] or 0.0),
        }
        for p in periods
    ]
    st.dataframe(rows, use_container_width=True, hide_index=True)

    n_final = sum(1 for p in periods if p[1] == "FINAL")
    n_draft = sum(1 for p in periods if p[1] == "DRAFT")
    n_empty = sum(1 for p in periods if p[1] == "EMPTY")
    st.caption(
        f"Lifecycle: **{n_final}** FINAL · **{n_draft}** DRAFT · **{n_empty}** EMPTY"
    )
