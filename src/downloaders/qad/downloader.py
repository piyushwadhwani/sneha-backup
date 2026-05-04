from __future__ import annotations

import time

from src.download_contracts import BaseDownloader, DownloadResult


class QADDownloader(BaseDownloader):
    """
    Downloads a file from the QAD web UI using Playwright browser automation.

    STUB - requires implementation
    To implement:
      1. Install playwright and browser binaries.
      2. Add login + navigation flow for your QAD environment.
      3. Trigger the export and save to self._dest_path().
      4. Validate download completeness and hash.

    Typical config in Download Sources:
      source_type:      qad_playwright
      host:             QAD web portal URL (e.g. https://qad.company.com)
      username:         QAD username
      password_env:     env var containing password
      remote_path:      optional report route/path inside QAD UI
      filename_pattern: optional UI export name pattern
    """

    def download(self) -> DownloadResult:
        t0 = time.time()
        self._ensure_dest_dir()
        dest = self._dest_path()

        try:
            _password = self._get_password()

            # TODO: Implement browser automation with Playwright.
            # Suggested skeleton:
            # from playwright.sync_api import sync_playwright
            # with sync_playwright() as p:
            #     browser = p.chromium.launch(headless=True)
            #     page = browser.new_page()
            #     page.goto(self.config.host, timeout=self.config.timeout_seconds * 1000)
            #     # Fill username/password, navigate to export page, trigger download,
            #     # and save file to `dest`.
            #     browser.close()

            raise NotImplementedError(
                f"QADDownloader is a stub. To enable browser-based QAD "
                f"download for '{self.config.file_key}':\n"
                f"  1. Open src/downloaders/qad/downloader.py\n"
                f"  2. Find QADDownloader.download()\n"
                f"  3. Implement the Playwright login and export steps in the TODO block\n"
                f"  4. Set source_type=qad_playwright and enabled=true in "
                f"config/settings.xlsx Download Sources"
            )

        except NotImplementedError:
            raise
        except Exception as e:
            return DownloadResult(
                file_key=self.config.file_key,
                dest_filename=self.config.dest_filename,
                status="failed",
                source_type="qad_playwright",
                dest_path=dest,
                size_bytes=None,
                sha256=None,
                duration_seconds=round(time.time() - t0, 3),
                error=str(e),
            )
