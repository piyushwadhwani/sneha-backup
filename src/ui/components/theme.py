"""Design tokens + format helpers.

Phase 6: all inline-style emission has moved to ``components.styles`` (single
global CSS block). This module is now palette + small format helpers only —
imported by pages that need consistent number / money / period formatting.
"""
from __future__ import annotations

# ---------------------------------------------------------------------------
# Core palette — kept for backward-compat and rare programmatic colour needs
# (e.g. building a small Plotly chart). Pages should NOT use these to emit
# inline styles — all chrome lives in ``styles.py``.
# ---------------------------------------------------------------------------
PALETTE: dict[str, str] = {
    "primary":     "#2563eb",
    "primary_bg":  "#eff6ff",
    "amber":       "#d97706",
    "amber_bg":    "#fef3c7",
    "green":       "#059669",
    "green_bg":    "#d1fae5",
    "red":         "#dc2626",
    "red_bg":      "#fee2e2",
    "violet":      "#7c3aed",
    "violet_bg":   "#ede9fe",
    "gray_text":   "#6b7280",
    "gray_dark":   "#374151",
    "gray_bg":     "#f9fafb",
    "gray_border": "#e5e7eb",
    "white":       "#ffffff",
}

STATUS_COLORS: dict[str, str] = {
    "EMPTY": PALETTE["gray_text"],
    "DRAFT": PALETTE["amber"],
    "FINAL": PALETTE["green"],
}

STATUS_BG: dict[str, str] = {
    "EMPTY": PALETTE["gray_bg"],
    "DRAFT": PALETTE["amber_bg"],
    "FINAL": PALETTE["green_bg"],
}


# ---------------------------------------------------------------------------
# Format helpers
# ---------------------------------------------------------------------------

_MONTH_NAMES = [
    "", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
]


def format_period_short(period: str) -> str:
    """Convert 'YYYY-MM' to e.g. 'Apr 2026'. Pass-through on parse failure."""
    try:
        y, m = period.split("-")
        return f"{_MONTH_NAMES[int(m)]} {y}"
    except Exception:
        return period


def compact_int(n: int | float) -> str:
    """Format integers/counts: 12345 -> '12.3k', 1500000 -> '1.5M'."""
    try:
        n = float(n)
    except Exception:
        return str(n)
    if abs(n) >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if abs(n) >= 1_000:
        return f"{n / 1_000:.1f}k"
    return f"{int(n):,}"


def compact_money(amount: float | int) -> str:
    """Format dollar amounts: 8200000 -> '$8.2M', 12345 -> '$12.3k'."""
    try:
        amount = float(amount)
    except Exception:
        return "$0"
    sign = "-" if amount < 0 else ""
    a = abs(amount)
    if a >= 1_000_000_000:
        return f"{sign}${a / 1_000_000_000:.2f}B"
    if a >= 1_000_000:
        return f"{sign}${a / 1_000_000:.2f}M"
    if a >= 1_000:
        return f"{sign}${a / 1_000:.1f}k"
    return f"{sign}${a:,.0f}"


def pct_delta(current: float, prior: float) -> tuple[str, bool] | None:
    """Return ('+3.2%', True) / ('-1.5%', False) or None if prior is 0/None."""
    if not prior:
        return None
    try:
        pct = (current - prior) / prior * 100.0
    except ZeroDivisionError:
        return None
    sign = "+" if pct >= 0 else ""
    return f"{sign}{pct:.1f}%", pct >= 0
