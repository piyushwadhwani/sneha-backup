"""Status banner — single prose line tinted by lifecycle status.

Class-based HTML emitted via ``st.html``. No inline styles.
"""
from __future__ import annotations

import html as _html

import streamlit as st


_KIND_CLASSES = {
    "empty": "status-banner--empty",
    "draft": "status-banner--draft",
    "final": "status-banner--final",
    "info":  "status-banner--info",
    "warn":  "status-banner--warn",
    "err":   "status-banner--err",
}


def status_banner(status: str, message: str) -> None:
    """Render a full-width banner.

    Args:
        status: 'EMPTY' | 'DRAFT' | 'FINAL' | 'INFO' | 'WARN' | 'ERR'.
        message: the prose copy after the status word.
    """
    label = (status or "EMPTY").upper()
    css_modifier = _KIND_CLASSES.get(label.lower(), "status-banner--info")
    st.html(
        f'<div class="status-banner {css_modifier}" role="status">'
        f'<span class="status-banner__label">{_html.escape(label)}</span>'
        f'<span class="status-banner__sep">&middot;</span>'
        f'<span>{_html.escape(message)}</span>'
        f'</div>'
    )
