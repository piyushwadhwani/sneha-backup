"""
Reusable QAD Playwright wait and click helpers.

All helpers accept explicit timeout values (int, milliseconds) or a
QADTimeouts object so that every call site stays readable and
no magic numbers appear outside timeouts.py.
"""
from __future__ import annotations

import logging
import time

from playwright.sync_api import Locator, Page
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import expect

from src.downloaders.qad.exceptions import QADFileDownloadError
from src.downloaders.qad.timeouts import QADTimeouts

LOGGER = logging.getLogger(__name__)

# Combined CSS selector for all known QAD/Kendo loading overlays.
_LOADING_MASK = (
    ".k-loading-mask, .q-loading, .q-busy-indicator, .k-loading-image"
)

# Default CSS selectors used to count grid data rows.
_DEFAULT_GRID_SELECTORS: list[str] = ["tr.k-master-row"]


# ---------------------------------------------------------------------------
# Loading-mask wait
# ---------------------------------------------------------------------------

def wait_no_qad_loading(page: Page, timeout: int) -> None:
    """
    Block until all visible QAD/Kendo loading overlays have disappeared.

    Silently ignores a timeout — callers that need stricter behaviour should
    check the result themselves.
    """
    try:
        page.locator(_LOADING_MASK).wait_for(state="hidden", timeout=timeout)
    except PlaywrightTimeoutError:
        LOGGER.debug("wait_no_qad_loading: loading mask still present after %dms", timeout)


# ---------------------------------------------------------------------------
# Clickability helpers
# ---------------------------------------------------------------------------

def wait_clickable(locator: Locator, timeout: int) -> Locator:
    """
    Wait for *locator* to be visible, enabled, and accept a trial click.

    Returns *locator* so callers can chain: ``wait_clickable(btn, t).click()``.
    """
    locator.wait_for(state="visible", timeout=timeout)
    expect(locator).to_be_enabled(timeout=timeout)
    locator.click(trial=True)
    return locator


def qad_click(
    page: Page,
    locator: Locator,
    timeouts: QADTimeouts,
    timeout: int | None = None,
) -> None:
    """
    Safe QAD click: clear loading overlays → verify clickable → click.

    *timeout* overrides the individual step timeout; defaults to
    ``timeouts.medium`` when omitted.
    """
    effective = timeout if timeout is not None else timeouts.medium
    wait_no_qad_loading(page, effective)
    wait_clickable(locator, effective).click()


# ---------------------------------------------------------------------------
# Shell readiness
# ---------------------------------------------------------------------------

def wait_qad_shell_ready(page: Page, timeouts: QADTimeouts) -> None:
    """
    Wait for the QAD shell navigation bar (domain selector) to be stable and
    all loading overlays to disappear.
    """
    wait_no_qad_loading(page, timeouts.medium)
    page.locator("#workspaceListDropdown").wait_for(
        state="visible", timeout=timeouts.medium
    )
    LOGGER.debug("QAD shell ready.")


# ---------------------------------------------------------------------------
# Grid stability
# ---------------------------------------------------------------------------

def wait_grid_stable(
    page: Page,
    timeouts: QADTimeouts,
    selectors: list[str] | None = None,
) -> None:
    """
    Wait for grid data rows to stop changing.

    Algorithm:
      - Polls every ``timeouts.grid_stability_interval`` ms.
      - Requires ``timeouts.grid_stable_hits`` consecutive checks with the
        same row count (including zero) before returning.
      - Uses ``timeouts.search`` as the hard deadline.
      - Raises QADFileDownloadError with the last known count if the deadline
        expires before stability is achieved.
    """
    active_sels = selectors or _DEFAULT_GRID_SELECTORS
    deadline = time.time() + timeouts.search / 1000
    stable_hits = 0
    last_count = -1

    while time.time() < deadline:
        # Always clear loading masks before counting rows.
        wait_no_qad_loading(page, timeouts.short)

        count = max((page.locator(s).count() for s in active_sels), default=0)
        LOGGER.debug(
            "Grid stability check: rows=%d last=%d hits=%d",
            count, last_count, stable_hits,
        )

        if count == last_count:
            stable_hits += 1
            if stable_hits >= timeouts.grid_stable_hits:
                LOGGER.info("Grid stable at %d row(s).", count)
                return
        else:
            stable_hits = 0
            last_count = count

        page.wait_for_timeout(timeouts.grid_stability_interval)

    raise QADFileDownloadError(
        f"Grid did not stabilize within {timeouts.search // 1_000}s "
        f"(last observed row count: {last_count})."
    )


# ---------------------------------------------------------------------------
# Page-load anchor
# ---------------------------------------------------------------------------

def wait_page_anchor(page: Page, selector: str, timeouts: QADTimeouts) -> None:
    """
    Wait for a known element to confirm the report page has fully loaded.

    Uses ``timeouts.page_load`` as the timeout.
    """
    page.locator(selector).first.wait_for(
        state="visible", timeout=timeouts.page_load
    )
    LOGGER.debug("Page anchor visible: %s", selector)
