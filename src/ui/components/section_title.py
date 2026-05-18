"""Section title — consistent H2-style heading with optional action slot.

Pattern:

    title, action_col = section_title("0. Period Management", action=True)
    with action_col:
        st.button("+ Create New Period")

If ``action`` is False, returns ``(None, None)`` — the title is rendered alone.
"""
from __future__ import annotations

import html as _html
from typing import Tuple

import streamlit as st


def page_title(text: str, subtitle: str | None = None) -> None:
    """Top-of-page title, e.g. "0. Period Management"."""
    st.html(f'<div class="page-title">{_html.escape(text)}</div>')
    if subtitle:
        st.html(f'<div class="page-subtitle">{_html.escape(subtitle)}</div>')


def section_title(
    text: str,
    *,
    lead: str | None = None,
    action: bool = False,
) -> Tuple[object | None, object | None]:
    """Render an H2-style heading.

    Args:
        text: heading text.
        lead: small grey caption rendered next to the title.
        action: when True, lays out [title | spacer | action col] and returns
                ``(left_col, action_col)`` so the caller can place a button.

    Returns:
        (left_col, action_col) when ``action=True`` else (None, None).
    """
    if not action:
        lead_html = (
            f'<span class="section-title__lead">{_html.escape(lead)}</span>'
            if lead else ""
        )
        st.html(
            f'<div class="section-title">'
            f'<span class="section-title__text">{_html.escape(text)}</span>'
            f'{lead_html}'
            f'</div>'
        )
        return None, None

    left_col, action_col = st.columns([6, 2])
    with left_col:
        lead_html = (
            f'<span class="section-title__lead">{_html.escape(lead)}</span>'
            if lead else ""
        )
        st.html(
            f'<div class="section-title">'
            f'<span class="section-title__text">{_html.escape(text)}</span>'
            f'{lead_html}'
            f'</div>'
        )
    return left_col, action_col
