"""Reusable Streamlit UI components.

Exports a small library of presentational helpers shared across pages:
    - ``status_pill``      — DRAFT/FINAL/EMPTY rendered as a coloured pill
    - ``kpi_card``         — single big-number card with optional delta
    - ``kpi_row``          — convenience wrapper rendering KPIs in a row
    - ``period_card``      — compact tile for the Period Operations strip
    - ``status_banner``    — full-width status bar at the top of the page
    - ``PALETTE``          — design-token palette
    - ``STATUS_COLORS``    — status -> hex map
"""
from __future__ import annotations

from .kpi_card import kpi_card, kpi_row
from .period_card import format_period_short, period_card
from .status_banner import status_banner
from .status_pill import status_pill
from .theme import (
    PALETTE,
    STATUS_BG,
    STATUS_COLORS,
    compact_int,
    compact_money,
    pct_delta,
)

__all__ = [
    "PALETTE",
    "STATUS_BG",
    "STATUS_COLORS",
    "compact_int",
    "compact_money",
    "format_period_short",
    "kpi_card",
    "kpi_row",
    "pct_delta",
    "period_card",
    "status_banner",
    "status_pill",
]
