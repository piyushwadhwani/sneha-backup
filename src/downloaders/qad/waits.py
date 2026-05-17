"""
Reusable QAD Playwright wait and click helpers.

All helpers accept explicit timeout values (int, milliseconds) or a
QADTimeouts object so that every call site stays readable and
no magic numbers appear outside timeouts.py.
"""
from __future__ import annotations

import logging
import time

from playwright.sync_api import Locator, Page, expect

from src.downloaders.qad.exceptions import QADFileDownloadError
from src.downloaders.qad.timeouts import QADTimeouts

LOGGER = logging.getLogger(__name__)

# Top-level loading overlays only.
# .k-loading-image is intentionally excluded: it is always a child of
# .k-loading-mask, so a selector that includes both matches parent + child
# simultaneously, which violates Playwright strict mode (resolved to N elements).
_LOADING_OVERLAY = ".k-loading-mask, .q-loading, .q-busy-indicator"

# Loading mask scoped to the main browse data grid.
# Scoping prevents unrelated page-level spinners from interfering and
# ensures the selector resolves to exactly one element inside the grid.
_GRID_LOADING_MASK = "#kGrid_BrowseDataGrid .k-loading-mask"

# Default CSS selectors used to count grid data rows.
_DEFAULT_GRID_SELECTORS: list[str] = ["tr.k-master-row"]


# ---------------------------------------------------------------------------
# Loading-mask waits
# ---------------------------------------------------------------------------

def wait_no_qad_loading(page: Page, timeout: int) -> None:
    """
    Block until all visible QAD/Kendo loading overlays have disappeared.

    Uses expect().to_have_count(0) with :visible so multiple simultaneous
    overlays are handled without strict-mode violations. Silently ignores
    a timeout — callers that need stricter behaviour should check the result
    themselves.
    """
    try:
        expect(
            page.locator(f"{_LOADING_OVERLAY}:visible")
        ).to_have_count(0, timeout=timeout)
    except AssertionError:
        LOGGER.debug("wait_no_qad_loading: overlay still visible after %dms", timeout)


def wait_for_grid_ready(page: Page, timeout: int) -> None:
    """
    Wait for the BrowseDataGrid loading mask specifically to disappear.

    Scoping to #kGrid_BrowseDataGrid isolates the grid's own loading mask
    from unrelated page-level spinners and eliminates strict-mode violations.
    Silently ignores a timeout.
    """
    try:
        expect(
            page.locator(f"{_GRID_LOADING_MASK}:visible")
        ).to_have_count(0, timeout=timeout)
    except AssertionError:
        LOGGER.debug("wait_for_grid_ready: grid mask still visible after %dms", timeout)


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

    On timeout, logs whether the element is in the DOM (attached but hidden)
    vs absent entirely — this distinguishes "wrong selector" from "right
    selector, page not ready yet" without needing a debugger attached.
    """
    locator = page.locator(selector).first
    try:
        locator.wait_for(state="visible", timeout=timeouts.page_load)
        LOGGER.debug("Page anchor visible: %s", selector)
    except Exception:
        try:
            count = page.locator(selector).count()
            url = page.url
        except Exception:
            count, url = -1, "<unknown>"
        if count > 0:
            LOGGER.error(
                "wait_page_anchor TIMEOUT: selector %r is in DOM (%d match%s) "
                "but never became visible within %dms. URL=%s. "
                "Likely the wrong anchor for this report — the element exists "
                "but is hidden until a later action makes it visible.",
                selector, count, "es" if count != 1 else "", timeouts.page_load, url,
            )
        else:
            LOGGER.error(
                "wait_page_anchor TIMEOUT: selector %r not found in DOM "
                "within %dms. URL=%s. Likely the page did not load, "
                "or the selector is misspelled / stale.",
                selector, timeouts.page_load, url,
            )
        raise
