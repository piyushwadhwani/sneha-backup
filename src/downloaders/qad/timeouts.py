"""
Centralized timeout configuration for QAD Playwright automation.

All timeout values are in milliseconds unless the field name ends with a
non-time unit (grid_stable_hits is a count, not a duration).

These values are ceilings, not target waits — every consumer polls and
exits as soon as the underlying work finishes. The defaults are sized for
the worst case (e.g. a hung browser) and should not be lowered for
performance; lowering them only causes earlier bail-outs on genuine hangs.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class QADTimeouts:
    # Short convenience waits -----------------------------------------------
    tiny: int = 2_000        # quick visibility probe, escape-hatch checks
    short: int = 10_000      # typical element interaction (click, fill, etc.)
    medium: int = 30_000     # shell ready, popup open, single-element waits

    # Page-level waits -------------------------------------------------------
    page_load: int = 300_000  # page.goto + anchor visibility after navigation

    # Search / export / inbox ------------------------------------------------
    search: int = 600_000    # full search cycle including grid stabilisation
    export: int = 600_000    # export dialog + iframe detection

    # Inbox polling ----------------------------------------------------------
    inbox_total: int = 20 * 60_000   # maximum total time spent polling
    inbox_poll_interval: int = 30_000  # wait between inbox refresh attempts

    # Grid stability ---------------------------------------------------------
    grid_stability_interval: int = 1_000  # ms between row-count checks
    grid_stable_hits: int = 2             # consecutive equal counts required
