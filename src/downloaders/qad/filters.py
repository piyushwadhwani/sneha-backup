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

from src.downloaders.qad.exceptions import QADFileDownloadError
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


def _get_value_input(
    row: Locator, seq: int, value_num: int, numeric: bool,
) -> tuple[Locator, bool]:
    """
    Return ``(input_locator, is_numeric_actual)`` for filter row *seq*,
    value slot *value_num*.

    NUMERIC fields → the Kendo SOURCE input (#scInteger{n}_{seq} or
    #scDecimal{n}_{seq}).  This input is intentionally ``display:none`` until
    the widget gains focus; _fill_value_input drives focus through the
    visible .k-formatted-value sibling so the swap happens naturally.

    STRING fields → the visible #scString{n}_{seq}.

    Tolerant of mis-typed ``numeric``: if the caller asked for numeric but
    the row is actually a string field (or vice versa), we fall back to the
    input that exists and log a warning.  The returned bool reflects the
    ACTUAL input type so the caller fills appropriately.
    """
    n = value_num

    string_loc = row.locator(f"#scString{n}_{seq}")
    integer_loc = row.locator(f"#scInteger{n}_{seq}")
    decimal_loc = row.locator(f"#scDecimal{n}_{seq}")

    has_string = string_loc.count() > 0
    has_integer = integer_loc.count() > 0
    has_decimal = decimal_loc.count() > 0

    if numeric:
        if has_integer:
            return integer_loc.first, True
        if has_decimal:
            return decimal_loc.first, True
        if has_string:
            LOGGER.warning(
                "Filter row %d value %d: configured numeric=True but only a "
                "string input is present in the DOM — falling back to string "
                "fill. Set numeric=False in the filter to silence this.",
                seq, n,
            )
            string_loc.wait_for(state="visible", timeout=10_000)
            return string_loc.first, False
        raise QADFileDownloadError(
            f"No value input (#scString{n}_{seq} / #scInteger{n}_{seq} / "
            f"#scDecimal{n}_{seq}) found in filter row {seq}."
        )

    # numeric=False requested
    if has_string:
        string_loc.wait_for(state="visible", timeout=10_000)
        return string_loc.first, False
    if has_integer or has_decimal:
        LOGGER.warning(
            "Filter row %d value %d: configured numeric=False but the row "
            "exposes a Kendo numeric input — falling back to numeric fill. "
            "Set numeric=True in the filter to silence this.",
            seq, n,
        )
        return (integer_loc if has_integer else decimal_loc).first, True
    raise QADFileDownloadError(
        f"No value input (#scString{n}_{seq} / #scInteger{n}_{seq} / "
        f"#scDecimal{n}_{seq}) found in filter row {seq}."
    )


def _enter_kendo_edit_mode(inp: Locator, page, timeout: int) -> str:
    """Bring a Kendo NumericTextBox into edit mode (source input visible + focused).

    Native-Playwright strategy stack — tried in order, first that works wins:

      1. Click the visible .k-formatted-value sibling with ``force=True``.
         Normal user flow; works when the formatted-value has a non-zero
         bounding box.

      2. Press Tab a few times.  After a prior numeric fill the focus may be
         parked on an intervening focusable element (e.g. #btnSearchVariable
         which lives between value1 and value2).  Pressing Tab walks focus
         forward until it lands on the formatted-value, at which point
         Kendo's focusin handler swaps in the source input.

    Returns a short string identifying which strategy succeeded.  Raises
    QADFileDownloadError if neither route makes the source visible.
    """
    formatted = inp.locator("xpath=..").locator("input.k-formatted-value")
    if formatted.count() == 0:
        raise QADFileDownloadError(
            "Could not locate .k-formatted-value sibling input for the "
            "Kendo NumericTextBox — DOM structure may have changed."
        )

    # Small settle wait: after a prior fill's blur, the wrapper can briefly
    # render with zero dimensions while Kendo transitions.
    page.wait_for_timeout(150)

    # Strategy 1: force click on the formatted-value display.
    try:
        formatted.first.click(timeout=timeout, force=True)
        inp.wait_for(state="visible", timeout=timeout)
        return "click_formatted"
    except Exception as click_exc:
        LOGGER.warning(
            "Formatted-value click failed (%s); falling back to Tab navigation.",
            type(click_exc).__name__,
        )

    # Strategy 2: Tab-walk focus until the source input becomes visible.
    # Bounded loop — typical depth is 1 (skip #btnSearchVariable) to 2.
    for tab_count in range(1, 5):
        page.keyboard.press("Tab")
        try:
            inp.wait_for(state="visible", timeout=400)
            LOGGER.info("Source visible after %d Tab key press(es).", tab_count)
            return f"tab_walk_{tab_count}"
        except Exception:
            continue

    raise QADFileDownloadError(
        "Could not bring numeric source input into edit mode — "
        "neither force-click on formatted-value nor Tab navigation worked. "
        "Check whether the widget is disabled or covered by an overlay."
    )


def _fill_value_input(inp: Locator, value: str, numeric: bool, timeout: int) -> None:
    """Fill *value* into a filter input using native Playwright actions only.

    NUMERIC path (Kendo NumericTextBox):
      1. Find the visible .k-formatted-value sibling inside the same
         .k-numeric-wrap as *inp*.  Both inputs are siblings.
      2. Click that formatted-value with ``force=True`` to bypass the
         aria-hidden actionability check.  The click reaches the DOM and
         triggers Kendo's focusin handler, which swaps the inputs:
         formatted-value gets display:none, source loses display:none and
         receives focus.
      3. Wait for the source input to become visible (confirms the swap).
      4. Drive keyboard input via ``page.keyboard`` — operates on whatever
         element has focus, which after the swap is the source input.

    STRING path: normal fill() on the visible input.
    """
    page = inp.page

    if numeric:
        # Numeric must be parseable so we fail fast on garbage values.
        try:
            int(value)
        except (TypeError, ValueError) as exc:
            raise QADFileDownloadError(
                f"Numeric filter value {value!r} is not parseable as int."
            ) from exc

        # Short probe: source may already be visible if a prior fill's Tab
        # chained focus into this widget (Kendo swapped it into edit mode).
        already_in_edit_mode = False
        try:
            inp.wait_for(state="visible", timeout=300)
            already_in_edit_mode = True
        except Exception:
            pass

        entry_mode = "tab_chain"
        if not already_in_edit_mode:
            entry_mode = _enter_kendo_edit_mode(inp, page, timeout)

        # page.keyboard operates on the currently focused element — which by
        # now is the source input (Kendo swapped on focus).  Select-all +
        # type replaces any prior-session value Kendo carried over.
        page.keyboard.press("Control+A")
        page.keyboard.type(value, delay=50)
        page.keyboard.press("Tab")
        LOGGER.info(
            "Numeric fill committed: value=%s (entry_mode=%s)",
            value, entry_mode,
        )
        return

    # String path — visible input, normal fill.
    wait_clickable(inp, timeout)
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
    Empty the advanced-search popup of any prior-session filter rows.

    Strategy (tries each in order, stops at the first that works):
      1. Click #btnSearchClearAll if it exists and is visible.  In some QAD
         versions this button is not present in the popup at all.
      2. Iteratively click the remove (#btnRemoveSearchCond ✕) button on
         extra rows until only one row remains.  QAD disables remove when
         sccount <= 1, so the first row always survives; apply_filters
         will overwrite it.

    *scope* should be the popup container Locator so all queries are scoped.
    Page-level Locators also work but may match unrelated elements.
    """
    # Strategy 1: Clear All button
    try:
        clear_btn = scope.locator("#btnSearchClearAll")
        if clear_btn.count() > 0 and clear_btn.is_visible(timeout=timeouts.short):
            clear_btn.click()
            LOGGER.info("Cleared filters via #btnSearchClearAll.")
            return
    except Exception as exc:
        LOGGER.debug("#btnSearchClearAll path failed: %s", exc)

    # Strategy 2: Iteratively remove rows.  QAD disables the X button when
    # only one row remains, so this naturally stops at row 1.
    LOGGER.info(
        "Clear All button not available; falling back to per-row remove."
    )
    removed = 0
    safety = 20  # avoid infinite loops if the DOM never updates
    while safety > 0:
        rows = scope.locator('tr[data-seq]')
        count = rows.count()
        if count <= 1:
            break
        last_row = rows.nth(count - 1)
        remove_btn = last_row.locator('#btnRemoveSearchCond')
        try:
            remove_btn.click(timeout=timeouts.short)
            removed += 1
        except Exception as exc:
            LOGGER.warning(
                "Per-row remove failed at row %d (%s); stopping.",
                count, type(exc).__name__,
            )
            break
        safety -= 1

    remaining = scope.locator('tr[data-seq]').count()
    LOGGER.info(
        "Per-row clear: removed %d row(s); %d row(s) remain (will be overwritten).",
        removed, remaining,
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
    if existing_rows > 1:
        LOGGER.warning(
            "apply_filters: popup has %d row(s) on entry — clear_filters "
            "did not fully empty the popup. Extra rows will be overwritten "
            "in sequence; any rows beyond the new filter count will remain.",
            existing_rows,
        )
    else:
        # 0 or 1 row is normal — QAD always leaves one empty placeholder
        # row after a successful Clear All click.
        LOGGER.info("apply_filters: popup has %d row(s) on entry (clean).", existing_rows)

    for i, f in enumerate(filters, start=1):
        row = _get_row(container, i)
        row.wait_for(state="visible", timeout=timeouts.short)

        _select_kendo_option(_get_field_dropdown(row, i), f.field_name, timeouts.short)
        _select_kendo_option(_get_operator_dropdown(row, i), f.operator, timeouts.short)

        # Kendo re-renders the value column(s) when the operator changes.
        # Read back the dropdown text so the log proves which operator
        # actually got selected (not just which was requested) — invaluable
        # when the value2 input later fails to become visible.
        try:
            actual_op = _get_operator_dropdown(row, i).inner_text(timeout=1000).strip()
            LOGGER.info(
                "Filter %d: field=%r operator requested=%r selected=%r",
                i, f.field_name, f.operator, actual_op,
            )
        except Exception:
            LOGGER.info(
                "Filter %d: field=%r operator requested=%r (selected=<unknown>)",
                i, f.field_name, f.operator,
            )
        # Brief settle so Kendo can render value1/value2 inputs after the
        # operator change.  150ms is plenty in practice and avoids relying
        # solely on the visibility wait inside _get_value_input.
        container.page.wait_for_timeout(150)

        if f.value1:
            inp, actual_numeric = _get_value_input(row, i, 1, numeric=f.numeric)
            _fill_value_input(inp, f.value1, actual_numeric, timeouts.short)

        if f.operator.lower() in {"range", "rg"} and f.value2:
            # Diagnostic: log which value2 source inputs are in DOM so we
            # can see whether the row stayed in single-value mode (operator
            # click did not switch to range) vs. some other issue.
            v2_string = row.locator(f"#scString2_{i}").count()
            v2_decimal = row.locator(f"#scDecimal2_{i}").count()
            v2_integer = row.locator(f"#scInteger2_{i}").count()
            LOGGER.info(
                "Filter %d value2 inputs in DOM: string=%d decimal=%d integer=%d",
                i, v2_string, v2_decimal, v2_integer,
            )
            try:
                inp2, actual_numeric2 = _get_value_input(row, i, 2, numeric=f.numeric)
                _fill_value_input(inp2, f.value2, actual_numeric2, timeouts.short)
            except Exception:
                LOGGER.error(
                    "Filter %d value2 fill failed. Verify QAD's actual operator "
                    "label (the dropdown text must match exactly, "
                    "case-insensitive) and confirm numeric=%s is correct for "
                    "field %r.",
                    i, f.numeric, f.field_name,
                )
                raise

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
