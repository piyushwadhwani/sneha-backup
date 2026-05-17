"""Design tokens shared by the Period Operations / Dashboard UI.

Single source of truth for the visual language. Components in this package
import PALETTE / STATUS_COLORS rather than hard-coding hex values, so a
palette tweak propagates everywhere.

No external CSS file: we lean on Streamlit's default sans font and inline
styles where colour is needed.
"""
from __future__ import annotations

# ---------------------------------------------------------------------------
# Core palette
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
    "gray_text":   "#6b7280",
    "gray_dark":   "#374151",
    "gray_bg":     "#f9fafb",
    "gray_border": "#e5e7eb",
    "white":       "#ffffff",
}

# Period lifecycle status colours — apply consistently everywhere a status
# is shown (pills, banners, audit, table).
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
# Type scale — two sizes only.  Keep restraint.
# ---------------------------------------------------------------------------
TYPE_KPI_NUMBER = "font-size:1.75rem;font-weight:600;line-height:1.1"
TYPE_KPI_LABEL  = "font-size:0.78rem;color:#6b7280;text-transform:uppercase;letter-spacing:0.04em"
TYPE_BODY       = "font-size:0.92rem;color:#374151"
TYPE_MUTED      = "font-size:0.80rem;color:#6b7280"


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
