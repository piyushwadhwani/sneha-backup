"""Top bar — shared chrome rendered at the top of every page.

Layout:

    [Reporting Period: <select>]   [status pill]  ......  [env]  [↻]  [?]

Writes the chosen period to ``st.session_state['selected_period']`` so
every page reads from one place. There are no per-page period selectors.
"""
from __future__ import annotations

import html as _html
import os
from typing import Iterable

import streamlit as st

from .status_pill import status_pill_html


def _status_kind_for(status: str | None) -> str:
    s = (status or "EMPTY").upper()
    if s == "FINAL":
        return "final"
    if s == "DRAFT":
        return "draft"
    return "empty"


def _format_period(period: str) -> str:
    try:
        y, m = period.split("-")
        months = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
                  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        return f"{months[int(m)]} {y}"
    except Exception:
        return period


def render_top_bar(
    period_options: Iterable[str],
    *,
    period_status_map: dict[str, str] | None = None,
    environment: str | None = None,
) -> str | None:
    """Render the shared top bar. Returns the selected period (or None).

    Args:
        period_options: list of YYYY-MM strings, most-recent first.
        period_status_map: optional {period: status} so the status pill can
            reflect the currently-selected period.
        environment: text shown in the env chip (defaults to env var
            FAR_ENV or 'LOCAL').
    """
    options = list(period_options)
    status_map = period_status_map or {}
    env = (environment or os.environ.get("FAR_ENV") or "LOCAL").upper()

    # Initial session state seed
    if options and "selected_period" not in st.session_state:
        st.session_state["selected_period"] = options[0]

    # If current selection is no longer valid, reset to most-recent
    if options and st.session_state.get("selected_period") not in options:
        st.session_state["selected_period"] = options[0]

    # ------------------------------------------------------------------
    # Layout: selectbox | status pill | spacer | env | refresh | help
    # ------------------------------------------------------------------
    cols = st.columns([3, 2, 4, 1.4, 0.6, 0.6])

    with cols[0]:
        if options:
            chosen = st.selectbox(
                "Reporting Period",
                options=options,
                format_func=_format_period,
                key="selected_period",
                label_visibility="visible",
            )
        else:
            st.selectbox(
                "Reporting Period",
                options=["(no periods yet)"],
                disabled=True,
                key="selected_period_placeholder",
                label_visibility="visible",
            )
            chosen = None

    with cols[1]:
        # Vertical alignment hack: render label-equivalent spacing then the pill
        st.write("")
        if chosen:
            kind = _status_kind_for(status_map.get(chosen))
            st.html(status_pill_html(status_map.get(chosen, "EMPTY"), kind=kind))

    with cols[2]:
        st.write("")  # spacer

    with cols[3]:
        st.write("")
        st.html(
            f'<div class="top-bar__env">{_html.escape(env)}</div>'
        )

    with cols[4]:
        st.write("")
        if st.button("↻", key="top_bar_refresh", help="Refresh the warehouse data"):
            st.cache_data.clear()
            st.rerun()

    with cols[5]:
        st.write("")
        with st.popover("?", help="Help & shortcuts"):
            st.markdown(
                "**Finance Automation Reporting System**\n\n"
                "- Pick the reporting period in the top bar; every page reads it.\n"
                "- Backend writes go through the warehouse only.\n"
                "- Use Period Management (page 0) to create / finalize periods.\n"
                "- Use Build & Run (page 4) to (re)load a period after staging files."
            )

    return chosen
