"""KPI card — class-based HTML via ``st.html``.

A single statistic with optional delta. Stack multiple in ``st.columns``
or use :func:`kpi_row` to render a row.
"""
from __future__ import annotations

import html as _html

import streamlit as st


def _format_value(value: str | int | float) -> str:
    if isinstance(value, (int, float)):
        return f"{value:,}"
    return str(value)


def kpi_card(
    label: str,
    value: str | int | float,
    delta: str | None = None,
    delta_positive: bool | None = None,
    *,
    accent: bool = False,
) -> None:
    """Render a single KPI card in the current container."""
    if delta is None:
        delta_html = ""
    else:
        if delta_positive is True:
            css = "kpi-card__delta-pos"
        elif delta_positive is False:
            css = "kpi-card__delta-neg"
        else:
            css = "kpi-card__delta-neutral"
        delta_html = f'<div class="{css}">{_html.escape(str(delta))}</div>'

    klass = "kpi-card kpi-card--accent" if accent else "kpi-card"
    st.html(
        f'<div class="{klass}">'
        f'<div class="kpi-card__label">{_html.escape(str(label))}</div>'
        f'<div class="kpi-card__value">{_html.escape(_format_value(value))}</div>'
        f'{delta_html}'
        f'</div>'
    )


def kpi_row(cards: list[dict]) -> None:
    """Render multiple KPI cards across a row of columns."""
    if not cards:
        return
    cols = st.columns(len(cards))
    for col, card in zip(cols, cards):
        with col:
            kpi_card(**card)
