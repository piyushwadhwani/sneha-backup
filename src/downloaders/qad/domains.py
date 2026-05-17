"""
QAD domain / workspace switching helpers.

Encapsulates inbox-close, shell-readiness, dropdown interaction,
confirmation popup handling, and post-switch verification.
"""
from __future__ import annotations

import logging

from playwright.sync_api import Page
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from src.downloaders.qad.exceptions import QADSessionError
from src.downloaders.qad.timeouts import QADTimeouts
from src.downloaders.qad.waits import wait_qad_shell_ready

LOGGER = logging.getLogger(__name__)


def close_inbox_if_open(page: Page, timeouts: QADTimeouts) -> None:
    """Dismiss the inbox dialog if it is currently open."""
    try:
        inbox_dialog = page.locator("#inboxDialog")
        if inbox_dialog.is_visible(timeout=timeouts.tiny):
            page.keyboard.press("Escape")
            inbox_dialog.wait_for(state="hidden", timeout=timeouts.short)
    except Exception:
        pass


def go_to_domain(page: Page, domain_name: str, timeouts: QADTimeouts) -> None:
    """
    Switch to *domain_name* in the QAD workspace dropdown.

    Steps:
      1. Close the inbox if open.
      2. Wait for the QAD shell to be stable.
      3. Attempt the dropdown selection up to 3 times.
      4. Handle any confirmation popup (with or without full navigation).
      5. Verify the dropdown now shows the requested domain.
      6. Wait for the shell to be stable again.

    Raises QADSessionError after 3 failed selection attempts.
    """
    close_inbox_if_open(page, timeouts)
    wait_qad_shell_ready(page, timeouts)

    dropdown_input = page.locator("#workspaceListDropdown .k-input")
    current_domain = dropdown_input.inner_text(timeout=timeouts.short).strip()

    if current_domain == domain_name:
        LOGGER.info("Already in domain: %s", domain_name)
        return

    LOGGER.info("Switching domain: %s → %s", current_domain, domain_name)

    for attempt in range(1, 4):
        try:
            dropdown_input.click(timeout=timeouts.short)
            option = page.get_by_role("option", name=domain_name, exact=True)
            option.wait_for(state="visible", timeout=timeouts.short)
            option.click(timeout=timeouts.short)
            break
        except Exception as exc:
            LOGGER.warning("Domain selection attempt %d failed: %s", attempt, exc)
            page.keyboard.press("Escape")
            page.wait_for_timeout(700)
    else:
        raise QADSessionError(
            f"Failed to select QAD domain after 3 attempts: '{domain_name}'"
        )

    # Handle optional confirmation popup.
    confirm_btn = page.locator("#qModalDialogConfirm")
    try:
        confirm_btn.wait_for(state="visible", timeout=30_000)
        try:
            with page.expect_navigation(
                wait_until="domcontentloaded", timeout=timeouts.page_load
            ):
                confirm_btn.click(timeout=timeouts.short)
        except Exception:
            # Some domain switches don't trigger a full page navigation.
            confirm_btn.click(timeout=timeouts.short)
    except PlaywrightTimeoutError:
        pass  # No confirmation dialog for this domain switch.

    # Verify the dropdown now reflects the new domain.
    page.locator("#workspaceListDropdown .k-input").filter(
        has_text=domain_name
    ).wait_for(state="visible", timeout=timeouts.page_load)

    wait_qad_shell_ready(page, timeouts)
    LOGGER.info("Switched to domain: %s", domain_name)
