"""Status pill — class-based HTML emitted via ``st.html``.

Render in a Streamlit container:

    status_pill("DRAFT")             # default: lifecycle status
    status_pill("OK",  kind="ok")    # validation result
    status_pill("12 issues", kind="warn")

The pill uses the CSS classes defined in ``components.styles``.
"""
from __future__ import annotations

import html as _html

import streamlit as st


_KIND_CLASSES = {
    "empty": "status-pill--empty",
    "draft": "status-pill--draft",
    "final": "status-pill--final",
    "ok":    "status-pill--ok",
    "warn":  "status-pill--warn",
    "err":   "status-pill--err",
    "info":  "status-pill--info",
}


def _class_for_status(label: str) -> str:
    key = label.strip().lower()
    if key in _KIND_CLASSES:
        return _KIND_CLASSES[key]
    return "status-pill--info"


def status_pill_html(label: str | None, kind: str | None = None) -> str:
    """Return the HTML snippet for a pill (for embedding in larger HTML blocks).

    For most callers, prefer :func:`status_pill` which writes directly to the
    current Streamlit container.
    """
    text = (label or "EMPTY").upper()
    css = _class_for_status(kind or text)
    safe = _html.escape(text)
    return (
        f'<span class="status-pill {css}" role="status">'
        f'<span class="status-pill__dot" aria-hidden="true"></span>'
        f'{safe}</span>'
    )


def status_pill(label: str | None, kind: str | None = None) -> None:
    """Render a status pill in the current Streamlit container."""
    st.html(status_pill_html(label, kind))
