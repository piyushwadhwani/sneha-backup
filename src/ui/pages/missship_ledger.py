"""Page 3 — MissShip Ledger.

Read-only view of the cross-month ledger filtered to rows whose origin or
deferred-to period equals the selected period. Edit / Delete are stubbed —
backend write paths are out of scope for Phase 6.
"""
from __future__ import annotations

import streamlit as st

from src import warehouse
from src.ui.components import (
    compact_money,
    format_period_short,
    kpi_card,
    section_title,
    status_pill,
)
from src.ui.services.page_helpers import (
    page_setup,
    require_period,
)


def _read_ledger(period: str):
    with warehouse.connect(read_only=True) as conn:
        df = conn.execute(
            "SELECT report_period, invoice_number, domain, original_inv_yyyymm, "
            "       effective_inv_yyyymm, origin_period, deferred_to_period, "
            "       reason, notes "
            "  FROM fact_misship_ledger "
            " WHERE origin_period = ? OR deferred_to_period = ? "
            " ORDER BY origin_period, invoice_number",
            [period, period],
        ).pl()
    return df


def _ledger_impact(period: str) -> dict:
    """Compute deferred-in / deferred-out dollar amounts."""
    with warehouse.connect(read_only=True) as conn:
        # Sum of revenue tied to misship invoices that moved OUT of this period
        out_total = conn.execute(
            "SELECT COALESCE(SUM(r.ext_inv_val), 0) "
            "  FROM fact_misship_ledger l "
            "  JOIN fact_revenue r "
            "    ON r.invoice_number = l.invoice_number "
            "   AND r.report_period  = l.origin_period "
            " WHERE l.origin_period = ?",
            [period],
        ).fetchone()[0]
        in_total = conn.execute(
            "SELECT COALESCE(SUM(r.ext_inv_val), 0) "
            "  FROM fact_misship_ledger l "
            "  JOIN fact_revenue r "
            "    ON r.invoice_number = l.invoice_number "
            "   AND r.report_period  = l.origin_period "
            " WHERE l.deferred_to_period = ?",
            [period],
        ).fetchone()[0]
    return {"out_total": float(out_total or 0.0),
            "in_total":  float(in_total or 0.0)}


def render() -> None:
    page_setup()
    period = require_period()
    if not period:
        return

    left_col, action_col = section_title("3. MissShip Ledger", action=True)
    with action_col:
        c_add, c_imp = st.columns(2)
        with c_add:
            st.button("+ Add MissShip", disabled=True, use_container_width=True,
                      help="Coming soon — backend write path not exposed.",
                      key="ms_add_btn")
        with c_imp:
            st.button("Import", disabled=True, use_container_width=True,
                      help="Coming soon — use the load_period CLI for now.",
                      key="ms_imp_btn")

    section_title(f"Active Ledger — {format_period_short(period)}")
    try:
        df = _read_ledger(period)
    except Exception as exc:
        st.error(f"Could not read ledger: {exc}")
        return

    if df.is_empty():
        st.info("No misship rows touch this period.")
    else:
        display = [
            {
                "MS ID":             f"{r['invoice_number']}-{r['origin_period']}",
                "Invoice":           r["invoice_number"],
                "Domain":            r["domain"],
                "Original Inv Month": r["original_inv_yyyymm"],
                "Deferred To":       r["deferred_to_period"],
                "Origin Period":     r["origin_period"],
                "Reason":            r["reason"],
            }
            for r in df.iter_rows(named=True)
        ]
        df_event = st.dataframe(
            display, use_container_width=True, hide_index=True,
            selection_mode="single-row", on_select="rerun",
            key="ms_ledger_table",
        )
        # Selection detail
        chosen_idx = None
        try:
            sel = df_event.selection.rows  # type: ignore[attr-defined]
            if sel:
                chosen_idx = sel[0]
        except Exception:
            chosen_idx = None

        if chosen_idx is not None:
            row = df.row(chosen_idx, named=True)
            section_title(f"Selected: {row['invoice_number']}")
            import html as _h
            rows_pairs = [
                ("Invoice",           row["invoice_number"]),
                ("Domain",            row["domain"]),
                ("Original Period",   row["original_inv_yyyymm"]),
                ("Effective Period",  row["effective_inv_yyyymm"]),
                ("Origin Period",     row["origin_period"]),
                ("Deferred To",       row["deferred_to_period"]),
                ("Reason",            row["reason"] or "—"),
                ("Notes",             row["notes"] or "—"),
            ]
            grid = "".join(
                f'<div class="detail-grid__k">{_h.escape(str(k))}</div>'
                f'<div class="detail-grid__v">{_h.escape(str(v))}</div>'
                for k, v in rows_pairs
            )
            st.html(f'<div class="detail-grid">{grid}</div>')

            c1, c2 = st.columns(2)
            with c1:
                if st.button("Edit ledger row", use_container_width=True,
                             key="ms_edit_btn"):
                    st.toast("Editing the ledger is coming soon.", icon="✎")
            with c2:
                if st.button("Delete ledger row", use_container_width=True,
                             key="ms_del_btn"):
                    st.toast("Deleting from the ledger is coming soon.", icon="🗑")

    section_title("Impact Preview")
    try:
        impact = _ledger_impact(period)
    except Exception as exc:
        st.warning(f"Could not compute impact: {exc}")
        return

    c1, c2 = st.columns(2)
    with c1:
        kpi_card("Deferred OUT of this period",
                 compact_money(impact["out_total"]),
                 accent=True)
    with c2:
        kpi_card("Deferred INTO this period",
                 compact_money(impact["in_total"]))


render()
