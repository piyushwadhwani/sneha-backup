"""Status banner — single prose line communicating the period state.

This is the ONE place we allow narrative copy in the main flow. Everywhere
else we lean on pills, KPIs, and labelled buttons.
"""
from __future__ import annotations

import streamlit as st

from .theme import PALETTE, STATUS_BG, STATUS_COLORS


def status_banner(status: str, message: str) -> None:
    """Render a full-width status banner tinted by lifecycle status.

    Args:
        status: 'EMPTY' | 'DRAFT' | 'FINAL'
        message: the prose copy after the status word.
    """
    label = (status or "EMPTY").upper()
    fg = STATUS_COLORS.get(label, PALETTE["gray_text"])
    bg = STATUS_BG.get(label, PALETTE["gray_bg"])

    st.markdown(
        f"""
        <div role="status" style="
            background:{bg};
            border-left:4px solid {fg};
            color:#111827;
            padding:12px 16px;
            border-radius:6px;
            margin:6px 0 12px 0;
            font-size:0.94rem;
        ">
          <strong style="color:{fg};letter-spacing:0.02em">{label}</strong>
          <span style="margin:0 8px;color:#9ca3af">&middot;</span>
          <span>{message}</span>
        </div>
        """,
        unsafe_allow_html=True,
    )
