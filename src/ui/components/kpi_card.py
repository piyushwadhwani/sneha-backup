"""KPI card component — a single statistic with optional delta.

Use inside an `st.columns()` cell, or stacked vertically in a sidebar-style
column. Renders inline-styled HTML via ``st.markdown(..., unsafe_allow_html=True)``
so we do not need an external stylesheet.
"""
from __future__ import annotations

import streamlit as st

from .theme import PALETTE, TYPE_KPI_LABEL, TYPE_KPI_NUMBER


def kpi_card(
    label: str,
    value: str | int | float,
    delta: str | None = None,
    delta_positive: bool | None = None,
    *,
    accent: str | None = None,
) -> None:
    """Render a KPI card inline in the current Streamlit container.

    Args:
        label: small uppercase label, e.g. "REVENUE ROWS".
        value: the big number — pre-format (e.g. "12.4k", "$8.2M", "—").
        delta: optional small line, e.g. "+3.2% vs Mar".
        delta_positive: tints delta green when True, red when False.
        accent: optional hex string used for a left border accent.
    """
    if isinstance(value, (int, float)):
        value_str = f"{value:,}"
    else:
        value_str = str(value)

    if delta is None:
        delta_html = ""
    else:
        if delta_positive is True:
            delta_color = PALETTE["green"]
        elif delta_positive is False:
            delta_color = PALETTE["red"]
        else:
            delta_color = PALETTE["gray_text"]
        delta_html = (
            f'<div style="font-size:0.78rem;color:{delta_color};'
            f'margin-top:4px;font-weight:500">{delta}</div>'
        )

    border_left = (
        f"border-left:3px solid {accent};" if accent else ""
    )

    st.markdown(
        f"""
        <div style="
            background:{PALETTE['white']};
            border:1px solid {PALETTE['gray_border']};
            {border_left}
            border-radius:8px;
            padding:14px 16px;
            margin-bottom:10px;
        ">
          <div style="{TYPE_KPI_LABEL}">{label}</div>
          <div style="{TYPE_KPI_NUMBER};margin-top:4px">{value_str}</div>
          {delta_html}
        </div>
        """,
        unsafe_allow_html=True,
    )


def kpi_row(cards: list[dict]) -> None:
    """Render multiple KPI cards across a row of columns.

    Each card dict accepts the same kwargs as :func:`kpi_card`.
    """
    if not cards:
        return
    cols = st.columns(len(cards))
    for col, card in zip(cols, cards):
        with col:
            kpi_card(**card)
