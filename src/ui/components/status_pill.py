"""Status pill component — render a period lifecycle status as a coloured pill.

Use:
    import streamlit as st
    from src.ui.components.status_pill import status_pill
    st.markdown(status_pill("DRAFT"), unsafe_allow_html=True)

The pill includes both the status word and a coloured dot, so it is readable
in monochrome / color-blind contexts.
"""
from __future__ import annotations

from .theme import PALETTE, STATUS_BG, STATUS_COLORS


def status_pill(status: str | None) -> str:
    """Return an HTML snippet for a status pill.

    Args:
        status: 'EMPTY' | 'DRAFT' | 'FINAL' (any unknown string is treated
                as a neutral pill with the literal status word).

    Returns:
        HTML string. Use with ``st.markdown(..., unsafe_allow_html=True)``.
    """
    label = (status or "EMPTY").upper()
    fg = STATUS_COLORS.get(label, PALETTE["gray_text"])
    bg = STATUS_BG.get(label, PALETTE["gray_bg"])
    border = fg

    return (
        f'<span style="'
        f'display:inline-flex;align-items:center;gap:6px;'
        f'background:{bg};color:{fg};'
        f'border:1px solid {border};'
        f'padding:2px 10px;border-radius:999px;'
        f'font-size:0.75rem;font-weight:600;letter-spacing:0.02em;'
        f'" role="status" aria-label="period status {label}">'
        f'<span style="display:inline-block;width:6px;height:6px;'
        f'border-radius:50%;background:{fg}" aria-hidden="true"></span>'
        f'{label}'
        f'</span>'
    )
