"""
QAD export dialog helpers.

Responsibilities:
  - Open the More toolbar and click the Export button.
  - Detect the export dialog iframe by polling page frames.
  - Fill in the filename and optionally select Excel (.xlsx).
  - Submit the export and raise QADFileDownloadError on failure.

Public surface:
  open_export_dialog(page, timeouts)
  get_export_frame(page, timeouts)
  submit_export(page, filename, timeouts, excel=True)
  export_report(page, filename, timeouts, excel=True)   ← convenience wrapper
"""
from __future__ import annotations

import logging
import time

from playwright.sync_api import Page

from src.downloaders.qad.exceptions import QADFileDownloadError
from src.downloaders.qad.timeouts import QADTimeouts
from src.downloaders.qad.waits import qad_click, wait_clickable

LOGGER = logging.getLogger(__name__)


def open_export_dialog(page: Page, timeouts: QADTimeouts) -> None:
    """
    Click the 'More' toolbar button and then the 'Export' menu item.

    Both clicks are guarded by qad_click() so loading overlays are cleared
    before each interaction.
    """
    more_btn = page.locator("#qMoreToolbarButton")
    qad_click(page, more_btn, timeouts, timeout=timeouts.short)
    LOGGER.debug("More toolbar opened.")

    export_btn = page.locator("#browseExportButton")
    qad_click(page, export_btn, timeouts, timeout=timeouts.short)
    LOGGER.debug("Export button clicked.")


def get_export_frame(page: Page, timeouts: QADTimeouts):
    """
    Poll page frames until the export dialog iframe is found.

    Detection is based on the presence of ``#browseExportDialog_fileNameInput``
    inside the frame.  Uses ``timeouts.export`` as the hard deadline.

    Returns the matching frame object.
    Raises QADFileDownloadError if no frame is found within the deadline.
    """
    deadline = time.time() + timeouts.export / 1_000
    last_log = 0.0

    while time.time() < deadline:
        now = time.time()
        if now - last_log >= 5:
            LOGGER.debug("Scanning %d frame(s) for export dialog.", len(page.frames))
            last_log = now

        for frame in page.frames:
            try:
                if frame.query_selector("#browseExportDialog_fileNameInput") is not None:
                    LOGGER.info("Export frame found: %s", frame.url)
                    return frame
            except Exception:
                continue

        page.wait_for_timeout(500)

    raise QADFileDownloadError(
        f"Export dialog iframe not found within {timeouts.export // 1_000}s."
    )


def submit_export(
    page: Page,
    filename: str,
    timeouts: QADTimeouts,
    excel: bool = True,
) -> None:
    """
    Fill in the export filename, optionally select Excel (.xlsx), then submit.

    Raises QADFileDownloadError if the submit button click fails.
    """
    frame = get_export_frame(page, timeouts)

    file_input = frame.locator("#browseExportDialog_fileNameInput")
    file_input.wait_for(state="visible", timeout=timeouts.short)
    file_input.fill("")
    file_input.type(filename, delay=50)
    file_input.press("Tab")
    LOGGER.debug("Export filename set: %s", filename)

    if excel:
        file_type_dd = (
            frame.locator("#browseExportDialog_fileTypeInput")
            .locator("xpath=..")
            .locator(".k-input")
        )
        wait_clickable(file_type_dd, timeouts.short).click()
        xlsx_option = frame.locator(
            "#browseExportDialog_fileTypeInput_listbox li",
            has_text="Excel (.xlsx)",
        )
        xlsx_option.wait_for(state="visible", timeout=timeouts.short)
        xlsx_option.click()
        LOGGER.debug("File type set to Excel (.xlsx).")

    try:
        frame.locator("#browseExportBtnExport").click(force=True)
    except Exception as exc:
        raise QADFileDownloadError(
            f"Export submit button click failed for '{filename}': {exc}"
        ) from exc

    LOGGER.info("Export submitted: %s", filename)


def export_report(
    page: Page,
    filename: str,
    timeouts: QADTimeouts,
    excel: bool = True,
) -> None:
    """
    Convenience wrapper: open the export dialog and submit in one call.

    Equivalent to calling open_export_dialog() then submit_export().
    """
    open_export_dialog(page, timeouts)
    submit_export(page, filename, timeouts, excel=excel)
