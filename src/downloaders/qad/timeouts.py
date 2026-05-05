"""
Centralized timeout configuration for QAD Playwright automation.

All timeout values are in milliseconds unless the field name ends with a
non-time unit (grid_stable_hits is a count, not a duration).

Override keys (accepted in config.options or qad_settings):
  timeout_tiny_seconds
  timeout_short_seconds
  timeout_medium_seconds
  timeout_page_load_seconds
  timeout_search_seconds
  timeout_export_seconds
  timeout_inbox_minutes          (minutes)
  timeout_inbox_poll_seconds
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from src.download_contracts import DownloadConfig


@dataclass(frozen=True)
class QADTimeouts:
    # Short convenience waits -----------------------------------------------
    tiny: int = 2_000        # quick visibility probe, escape-hatch checks
    short: int = 10_000      # typical element interaction (click, fill, etc.)
    medium: int = 30_000     # shell ready, popup open, single-element waits

    # Page-level waits -------------------------------------------------------
    page_load: int = 90_000  # page.goto + anchor visibility after navigation

    # Search / export / inbox ------------------------------------------------
    search: int = 120_000    # full search cycle including grid stabilisation
    export: int = 120_000    # export dialog + iframe detection

    # Inbox polling ----------------------------------------------------------
    inbox_total: int = 20 * 60_000   # maximum total time spent polling
    inbox_poll_interval: int = 30_000  # wait between inbox refresh attempts

    # Grid stability ---------------------------------------------------------
    grid_stability_interval: int = 1_000  # ms between row-count checks
    grid_stable_hits: int = 2             # consecutive equal counts required


# ---------------------------------------------------------------------------
# Key → (dataclass field name, default_value_seconds)
# Special: "timeout_inbox_minutes" is stored in *minutes*, not seconds.
# ---------------------------------------------------------------------------
_KEY_MAP: dict[str, tuple[str, float]] = {
    "timeout_tiny_seconds":       ("tiny",               2.0),
    "timeout_short_seconds":      ("short",             10.0),
    "timeout_medium_seconds":     ("medium",            30.0),
    "timeout_page_load_seconds":  ("page_load",         90.0),
    "timeout_search_seconds":     ("search",           120.0),
    "timeout_export_seconds":     ("export",           120.0),
    "timeout_inbox_minutes":      ("inbox_total",        20.0),   # minutes
    "timeout_inbox_poll_seconds": ("inbox_poll_interval", 30.0),
}


def resolve_timeouts(
    config: DownloadConfig,
    qad_settings: Optional[dict[str, str]] = None,
) -> QADTimeouts:
    """
    Build a QADTimeouts from config.options / qad_settings overrides.

    Precedence (highest first):
      1. config.options[key]
      2. qad_settings[key]
      3. QADTimeouts defaults
    """
    options = dict(config.options or {})
    settings = qad_settings or {}
    overrides: dict[str, int] = {}

    for key, (field, _) in _KEY_MAP.items():
        raw = options.get(key) or settings.get(key, "")
        if not raw:
            continue
        try:
            val = float(raw)
        except (ValueError, TypeError):
            continue
        if val <= 0:
            continue
        if key == "timeout_inbox_minutes":
            overrides[field] = int(val * 60_000)
        else:
            overrides[field] = int(val * 1_000)

    return QADTimeouts(**overrides)
