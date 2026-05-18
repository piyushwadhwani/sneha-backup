"""Reusable Streamlit UI components — class-based HTML only.

All visual chrome (pills / cards / banners / titles) emits HTML through
``st.html`` using the classes defined in :mod:`components.styles`. The page
modules must NOT use ``unsafe_allow_html=True`` anywhere.
"""
from __future__ import annotations

from .kpi_card import kpi_card, kpi_row
from .section_title import page_title, section_title
from .status_banner import status_banner
from .status_pill import status_pill, status_pill_html
from .styles import inject_global_styles
from .theme import (
    PALETTE,
    STATUS_BG,
    STATUS_COLORS,
    compact_int,
    compact_money,
    format_period_short,
    pct_delta,
)
from .top_bar import render_top_bar

__all__ = [
    "PALETTE",
    "STATUS_BG",
    "STATUS_COLORS",
    "compact_int",
    "compact_money",
    "format_period_short",
    "inject_global_styles",
    "kpi_card",
    "kpi_row",
    "page_title",
    "pct_delta",
    "render_top_bar",
    "section_title",
    "status_banner",
    "status_pill",
    "status_pill_html",
]
