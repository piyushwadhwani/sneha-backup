"""
QAD inbox / notifications-pane helpers.

Responsibilities:
  - Open the inbox dialog and navigate to the Notifications tab.
  - Poll for a download link matching a filename prefix.
  - Download the file via the authenticated browser session.
  - Build absolute download URLs safely from the current page URL.

Public surface:
  open_inbox(page, timeouts)
  poll_inbox_for_download(page, filename, output_dir, timeouts) -> Path
"""
from __future__ import annotations

import logging
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

from playwright.sync_api import Page

from src.downloaders.qad.exceptions import QADFileDownloadError
from src.downloaders.qad.timeouts import QADTimeouts

LOGGER = logging.getLogger(__name__)


def open_inbox(page: Page, timeouts: QADTimeouts) -> None:
    """
    Open the QAD inbox dialog and activate the Notifications tab.

    If the inbox is already open the button click is skipped.
    """
    page.locator("#inboxButton").wait_for(state="visible", timeout=timeouts.short)

    inbox_dialog = page.locator("#inboxDialog")
    if not inbox_dialog.is_visible():
        page.locator("#inboxButton").click()
        inbox_dialog.wait_for(state="visible", timeout=timeouts.short)

    notifications_tab = page.locator("#inboxTab li").filter(has_text="Notifications")
    notifications_tab.wait_for(state="visible", timeout=timeouts.short)
    notifications_tab.click()

    page.locator("#notificationsPane").wait_for(state="visible", timeout=timeouts.short)
    LOGGER.info("Inbox opened on Notifications tab.")


def _build_download_url(page_url: str, href: str) -> str:
    """
    Construct an absolute QAD download URL from the current page URL and a
    (potentially relative) href.

    QAD CloudERP notification links are typically relative paths such as
    ``/clouderp/report/download?fileName=...``.
    """
    if href.startswith(("http://", "https://")):
        return href

    parsed = urlparse(page_url)
    if "/clouderp/" in page_url:
        base = page_url.split("#")[0].split("/clouderp/")[0] + "/clouderp/"
    else:
        base = f"{parsed.scheme}://{parsed.netloc}/"

    return urljoin(base, href)


def poll_inbox_for_download(
    page: Page,
    filename: str,
    output_dir: Path,
    timeouts: QADTimeouts,
) -> Path:
    """
    Repeatedly check the notifications pane for a link containing *filename*.

    On each iteration after the first the inbox refresh button is clicked.
    The file is downloaded using the authenticated ``page.request`` session
    and saved under *output_dir*.

    Uses ``timeouts.inbox_total`` as the overall deadline and
    ``timeouts.inbox_poll_interval`` as the wait between checks.

    Returns the local Path of the saved file.
    Raises QADFileDownloadError if no matching file appears before the deadline.
    """
    LOGGER.info("Inbox polling started for: %s", filename)
    output_dir.mkdir(parents=True, exist_ok=True)

    deadline = time.time() + timeouts.inbox_total / 1_000
    attempt = 0

    while time.time() < deadline:
        if attempt > 0:
            page.locator("#inboxRefresh").click()
            page.wait_for_timeout(3_000)

        links = page.locator(f"#notificationsPane a[href*='{filename}']")
        count = links.count()
        remaining = int(deadline - time.time())
        LOGGER.info(
            "Inbox check #%d: %d match(es) for '%s' (%ds remaining)",
            attempt + 1,
            count,
            filename,
            remaining,
        )

        if count > 0:
            href = links.first.get_attribute("href") or ""
            full_url = _build_download_url(page.url, href)
            LOGGER.info("File ready — downloading from: %s", full_url)

            response = page.request.get(full_url)
            if not response.ok:
                raise QADFileDownloadError(
                    f"Inbox download failed: HTTP {response.status} "
                    f"{response.status_text} — URL: {full_url}"
                )

            # Prefer the server-supplied filename embedded in the href.
            actual_name = (
                href.split("fileName=")[-1] if "fileName=" in href else f"{filename}.xlsx"
            )
            out_path = output_dir / actual_name
            out_path.write_bytes(response.body())
            LOGGER.info("File downloaded to: %s", out_path)
            return out_path

        page.wait_for_timeout(timeouts.inbox_poll_interval)
        attempt += 1

    raise QADFileDownloadError(
        f"File matching '{filename}' not found in inbox after "
        f"{timeouts.inbox_total // 60_000} minutes."
    )
