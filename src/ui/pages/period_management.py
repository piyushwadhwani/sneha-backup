"""Page 0 — Period Management.

Status overview + per-period details panel + finalize / unfinalize.
Create New Period opens an inline dialog.
"""
from __future__ import annotations

import re
from datetime import datetime

import streamlit as st

from src import warehouse
from src.ui.components import (
    compact_money,
    format_period_short,
    page_title,
    section_title,
    status_pill,
)
from src.ui.services.page_helpers import (
    list_periods,
    page_setup,
)


_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _create_period_dialog_body() -> None:
    today = datetime.today()
    default_period = f"{today.year:04d}-{today.month:02d}"
    new_period = st.text_input(
        "Reporting period (YYYY-MM)",
        value=default_period,
        key="pm_new_period_input",
    )
    if st.button("Initialize period", type="primary",
                 key="pm_new_period_btn", use_container_width=True):
        if not _MONTH_RE.match(new_period or ""):
            st.error("Period must be in YYYY-MM format.")
            return
        try:
            with warehouse.connect() as conn:
                warehouse.init_schema(conn)
                exists = conn.execute(
                    "SELECT 1 FROM control_period WHERE report_period = ?",
                    [new_period],
                ).fetchone()
                if exists:
                    st.warning(f"Period {new_period} already exists.")
                    return
                conn.execute(
                    "INSERT INTO control_period (report_period, status, updated_at) "
                    "VALUES (?, 'EMPTY', CURRENT_TIMESTAMP)",
                    [new_period],
                )
            st.success(f"Period {new_period} initialized (status=EMPTY).")
            st.session_state["selected_period"] = new_period
            st.session_state.pop("pm_show_create", None)
            st.rerun()
        except Exception as exc:
            st.error(f"Failed to initialize period: {exc}")


def _render_overview(periods: list[dict]) -> str | None:
    """Render the Period Status Overview dataframe. Return user-selected period."""
    if not periods:
        st.info("No periods yet. Use **+ Create New Period** above to begin.")
        return None

    rows = [
        {
            "Period":         p["period"],
            "Status":         p["status"],
            "Finalized At":   str(p["finalized_at"])[:19] if p["finalized_at"] else "",
            "Finalized By":   p["finalized_by"] or "",
            "Source Run ID":  (p["last_load_run_id"] or "")[:8],
            "Control Total":  p["control_total"],
        }
        for p in periods
    ]
    df_event = st.dataframe(
        rows,
        use_container_width=True,
        hide_index=True,
        height=min(420, 50 + 36 * len(rows)),
        column_config={
            "Period":        st.column_config.TextColumn(width="small"),
            "Status":        st.column_config.TextColumn(width="small"),
            "Control Total": st.column_config.NumberColumn(format="$%.0f"),
        },
        selection_mode="single-row",
        on_select="rerun",
        key="pm_overview_table",
    )

    # selection_mode and on_select require Streamlit >= 1.35; older versions
    # return None or a different shape. Fall back to the top-bar selection.
    chosen = None
    try:
        selected_rows = df_event.selection.rows  # type: ignore[attr-defined]
        if selected_rows:
            chosen = periods[selected_rows[0]]["period"]
    except Exception:
        chosen = None
    return chosen


def _render_details(period_row: dict) -> None:
    section_title(
        f"Period Details — {format_period_short(period_row['period'])}",
        lead=period_row["period"],
    )

    left, right = st.columns([3, 2])

    with left:
        status_pill(period_row["status"])
        st.write("")
        rows = [
            ("Status",         period_row["status"]),
            ("Created At",     str(period_row["updated_at"])[:19]
                                if period_row["updated_at"] else "—"),
            ("Created By",     "—"),
            ("Last Load Run",  (period_row["last_load_run_id"] or "—")[:12]),
            ("Last Built At",  str(period_row["updated_at"])[:19]
                                if period_row["updated_at"] else "—"),
            ("Control Total",  compact_money(period_row["control_total"])),
            ("Finalized At",   str(period_row["finalized_at"])[:19]
                                if period_row["finalized_at"] else "—"),
            ("Finalized By",   period_row["finalized_by"] or "—"),
        ]
        import html as _h
        grid = "".join(
            f'<div class="detail-grid__k">{_h.escape(k)}</div>'
            f'<div class="detail-grid__v">{_h.escape(str(v))}</div>'
            for k, v in rows
        )
        st.html(f'<div class="detail-grid">{grid}</div>')

    with right:
        st.html('<div class="muted-caption">Actions</div>')
        config = st.session_state.get("active_config", {}) or {}

        if period_row["status"] in ("EMPTY", "DRAFT"):
            if st.button("Finalize Period", type="primary",
                         use_container_width=True,
                         key="pm_finalize_btn",
                         disabled=(period_row["status"] == "EMPTY")):
                try:
                    res = warehouse.finalize_period(
                        period_row["period"], "ui", config,
                    )
                    st.success(f"Period {res['period']} finalized at "
                               f"{res['finalized_at']}.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Finalize failed: {exc}")
            if period_row["status"] == "EMPTY":
                st.caption("Load at least one period of data before finalizing.")

        if period_row["status"] == "FINAL":
            reason = st.text_input(
                "Reason for unfinalize", key="pm_unfin_reason",
                placeholder="why are you re-opening this period?",
            )
            if st.button("Unfinalize Period", type="primary",
                         use_container_width=True, key="pm_unfin_btn"):
                try:
                    warehouse.unfinalize_period(
                        period_row["period"], "ui", reason or "", config,
                    )
                    st.success(f"Period {period_row['period']} re-opened "
                               "for writes.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Unfinalize failed: {exc}")

        st.button("Edit Period (notes / metadata)", disabled=True,
                  help="Coming soon — backend write paths are not yet exposed.",
                  use_container_width=True, key="pm_edit_btn")


def render() -> None:
    page_setup()

    left_col, action_col = section_title("0. Period Management", action=True)
    with action_col:
        if st.button("+ Create New Period", type="primary",
                     use_container_width=True, key="pm_create_open"):
            st.session_state["pm_show_create"] = True

    if st.session_state.get("pm_show_create"):
        with st.expander("Create New Period", expanded=True):
            _create_period_dialog_body()

    section_title("Period Status Overview")
    periods = list_periods()
    chosen_from_table = _render_overview(periods)

    # Resolve the active period for the details pane: prefer in-table
    # selection, else top-bar selection.
    active_period = chosen_from_table or st.session_state.get("selected_period")
    if not active_period or not periods:
        return

    row = next((p for p in periods if p["period"] == active_period), None)
    if not row:
        return

    _render_details(row)


render()
