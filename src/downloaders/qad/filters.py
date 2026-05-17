"""
QAD advanced-search filter helpers.

Public surface:
  QADFilter           — immutable description of one filter row
  open_advanced_search(page, timeouts) -> Locator
  clear_filters_if_available(page, timeouts)
  apply_filters(container, filters, timeouts)
  submit_search(page, container, timeouts)

All private helpers (prefixed with _) work with Kendo grid filter rows and
are intentionally free of report-specific field names or values.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from playwright.sync_api import Locator, Page

from src.downloaders.qad.timeouts import QADTimeouts
from src.downloaders.qad.waits import (
    qad_click,
    wait_clickable,
    wait_grid_stable,
    wait_no_qad_loading,
)

LOGGER = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Filter descriptor
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class QADFilter:
    """Describes one row in the QAD advanced-search filter grid."""

    field_name: str
    operator: str
    value1: str = ""
    value2: str = ""
    numeric: bool = False   # True → use Kendo numeric input (type + Tab)


# ---------------------------------------------------------------------------
# Private row-level helpers
# ---------------------------------------------------------------------------

def _select_kendo_option(dropdown: Locator, option_text: str, timeout: int) -> None:
    """Open a Kendo dropdown and click the matching option."""
    page = dropdown.page
    wait_clickable(dropdown, timeout).click()
    option = page.get_by_role("option", name=option_text, exact=True)
    option.wait_for(state="visible", timeout=timeout)
    option.click(timeout=timeout)


def _get_row(container: Locator, seq: int) -> Locator:
    return container.locator(f'tr[data-seq="{seq}"]')


def _get_field_dropdown(row: Locator, seq: int) -> Locator:
    return row.locator(f"#scFieldList_{seq}").locator("xpath=..").locator(".k-input")


def _get_operator_dropdown(row: Locator, seq: int) -> Locator:
    return row.locator(f"#scCondList_{seq}").locator("xpath=..").locator(".k-input")


def _get_value_input(row: Locator, seq: int, value_num: int) -> Locator:
    """
    Return the first visible value input for filter row *seq*, value slot *value_num*.

    Tries string, decimal, and integer Kendo input variants in that order.
    """
    n = value_num
    string_loc = row.locator(f"#scString{n}_{seq}")
    decimal_loc = (
        row.locator(f"#scDecimal{n}_{seq}")
        .locator("xpath=..")
        .locator("input.k-formatted-value")
    )
    integer_loc = (
        row.locator(f"#scInteger{n}_{seq}")
        .locator("xpath=..")
        .locator("input.k-formatted-value")
    )
    candidates = string_loc.or_(decimal_loc).or_(integer_loc)
    candidates.first.wait_for(state="visible", timeout=10_000)
    return candidates.first


def _fill_value_input(inp: Locator, value: str, numeric: bool, timeout: int) -> None:
    """Fill *value* into an input, using keyboard-based entry for numeric Kendo fields."""
    wait_clickable(inp, timeout)
    if numeric:
        inp.click()
        inp.press("Control+A")
        inp.type(value, delay=100)
        inp.press("Tab")
    else:
        inp.fill(value)
        inp.press("Tab")


def _click_add_row(container: Locator, timeout: int) -> None:
    """Click the 'Add' button to append a new filter row."""
    add_btn = container.locator("#btnAddSearchCond").last
    wait_clickable(add_btn, timeout).click()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def open_advanced_search(page: Page, timeouts: QADTimeouts) -> Locator:
    """
    Return the ``#browseAdvanceSearchPopup`` locator, opening it first if needed.

    For GL Transaction reports the popup is already visible after page load.
    For Backlog / Revenue reports the advance-search button must be clicked.
    """
    container = page.locator("#browseAdvanceSearchPopup")
    if container.is_visible(timeout=500):
        LOGGER.debug("Advanced search popup already open.")
        return container

    advance_btn = page.locator("#btnSearchAdvance")
    qad_click(page, advance_btn, timeouts, timeout=timeouts.medium)
    container.wait_for(state="visible", timeout=timeouts.medium)
    LOGGER.info("Advanced search popup opened.")
    return container


def clear_filters_if_available(
    scope,
    timeouts: QADTimeouts,
) -> None:
    """
    Click the 'Clear All' filter button if present and visible.

    *scope* may be a Page (legacy callers) or a Locator (the popup container).
    Pass the popup container when possible so the search is scoped — the
    Clear button lives INSIDE #browseAdvanceSearchPopup and only becomes
    visible once the popup is open.  Logs whether the click happened so a
    silent no-op is visible in the console.
    """
    try:
        clear_btn = scope.locator("#btnSearchClearAll")
        clear_btn.wait_for(state="visible", timeout=timeouts.short)
        clear_btn.click()
        LOGGER.info("Existing search filters cleared via #btnSearchClearAll.")
    except Exception as exc:
        LOGGER.warning(
            "clear_filters: 'Clear All' button not actionable (%s). "
            "Stale filter rows may remain in the popup.",
            type(exc).__name__,
        )


def apply_filters(
    container: Locator,
    filters: list[QADFilter],
    timeouts: QADTimeouts,
) -> None:
    """
    Apply each QADFilter as a row in the advanced-search popup.

    For multi-filter sets an 'Add' row click is inserted between filters.
    Range operators fill both value1 and value2.

    Logs the popup row count before and after so a "stale rows left over
    from a previous run" situation is visible without a debugger.  Existing
    rows would cause apply_filters to overwrite their dropdowns row-by-row
    — which is rarely what the caller wants — so a WARN is emitted when the
    popup is not empty on entry.
    """
    existing_rows = container.locator('tr[data-seq]').count()
    if existing_rows > 0:
        LOGGER.warning(
            "apply_filters: popup already has %d row(s) on entry — clear_filters "
            "did not run or had no effect. Filter rows will be overwritten in "
            "sequence; any rows beyond the new filter count will remain stale.",
            existing_rows,
        )
    else:
        LOGGER.info("apply_filters: popup is empty on entry.")

    for i, f in enumerate(filters, start=1):
        row = _get_row(container, i)
        row.wait_for(state="visible", timeout=timeouts.short)

        _select_kendo_option(_get_field_dropdown(row, i), f.field_name, timeouts.short)
        _select_kendo_option(_get_operator_dropdown(row, i), f.operator, timeouts.short)

        if f.value1:
            _fill_value_input(
                _get_value_input(row, i, 1), f.value1, f.numeric, timeouts.short
            )

        if f.operator.lower() in {"range", "rg"} and f.value2:
            _fill_value_input(
                _get_value_input(row, i, 2), f.value2, f.numeric, timeouts.short
            )

        if i < len(filters):
            _click_add_row(container, timeouts.short)

    final_rows = container.locator('tr[data-seq]').count()
    LOGGER.info(
        "Applied %d filter(s); popup now has %d row(s).",
        len(filters), final_rows,
    )
    if final_rows > len(filters):
        LOGGER.warning(
            "apply_filters: popup has %d row(s) but only %d filter(s) were "
            "configured — %d stale row(s) remain and will be sent with the search.",
            final_rows, len(filters), final_rows - len(filters),
        )


def submit_search(page: Page, container: Locator, timeouts: QADTimeouts) -> None:
    """
    Click the search submit button and wait for the result grid to stabilise.

    Waits for loading masks to disappear then uses wait_grid_stable() to
    confirm the grid has settled before returning.
    """
    search_btn = container.locator("#btnSaveSearchCond")
    wait_clickable(search_btn, timeouts.short).click()
    LOGGER.info("Search submitted.")

    wait_no_qad_loading(page, timeouts.search)
    wait_grid_stable(page, timeouts)
    LOGGER.info("Grid stable after search.")
