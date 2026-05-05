from __future__ import annotations

import json
import logging
import shutil
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

from playwright.sync_api import Locator, Page
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import expect

from src.download_contracts import DownloadConfig, DownloadResult
from src.downloaders.qad.downloader import QADDownloader
from src.downloaders.qad.exceptions import QADFileDownloadError, QADSessionError
from src.utils import sha256_file

LOGGER = logging.getLogger(__name__)
_INFO_LOG_FILENAME = "qad_report_downloader_info.log"


def _resolve_info_log_path(config: DownloadConfig) -> Path:
    """Resolve where this module should write its dedicated INFO log file."""
    options = dict(config.options or {})
    log_path = str(options.get("log_path", "")).strip()
    if log_path:
        return Path(log_path)
    return Path(config.dest_dir) / _INFO_LOG_FILENAME


def _ensure_info_file_logging(config: DownloadConfig) -> Path:
    """Attach a file handler to this module logger so INFO logs are always persisted."""
    log_file = _resolve_info_log_path(config)
    log_file.parent.mkdir(parents=True, exist_ok=True)

    target = log_file.resolve()
    for handler in LOGGER.handlers:
        if isinstance(handler, logging.FileHandler):
            try:
                if Path(handler.baseFilename).resolve() == target:
                    LOGGER.setLevel(logging.INFO)
                    return log_file
            except Exception:
                continue

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    )
    LOGGER.addHandler(file_handler)
    LOGGER.setLevel(logging.INFO)
    return log_file


class QADReportDownloader(QADDownloader):
    """
    Extends QADDownloader with reusable QAD browse/filter/export/inbox-poll flow.

    Each DownloadConfig must carry these options:
      report_type          backlog | gl_transaction | revenue
      domain               e.g. "HSIOUSA, 6011"
      filename_prefix      e.g. "HSIOUSA_BACKLOG"
      report_url           direct URL  (OR)
      report_url_key       key in qad_settings pointing to the URL
      filters              JSON array of filter dicts (supports {yyyymm} token)
      reporting_yyyymm     e.g. "202604"  (injected by download_many if month= given)
      page_loading_timeout_seconds   default 120
      export_wait_timeout_seconds    default 60
      post_search_wait_seconds       default 90  (backlog/gl_transaction)
      inbox_poll_minutes             default 10
      export_as_excel      "true" to select Excel file type (auto-set for gl_transaction)
    """

    source_type = "qad_report"

    # ------------------------------------------------------------------
    # Shell / shell-state helpers
    # ------------------------------------------------------------------

    def close_inbox_if_open(self, page: Page) -> None:
        try:
            inbox_dialog = page.locator("#inboxDialog")
            if inbox_dialog.is_visible(timeout=1000):
                page.keyboard.press("Escape")
                inbox_dialog.wait_for(state="hidden", timeout=5000)
        except Exception:
            pass

    def wait_qad_shell_ready(self, page: Page) -> None:
        page.locator(".k-loading-mask, .q-loading, .q-busy-indicator").wait_for(
            state="hidden", timeout=30000
        )
        page.locator("#workspaceListDropdown").wait_for(state="visible", timeout=30000)

    def wait_for_grid_ready(self, page: Page, timeout_ms: int = 30000) -> None:
        """Wait for the browse grid to finish loading."""
        page.locator(".k-loading-mask, .q-loading, .q-busy-indicator").wait_for(
            state="hidden", timeout=timeout_ms
        )
        LOGGER.debug("Browse grid ready")

    def go_to_domain(self, page: Page, domain_name: str) -> None:
        self.close_inbox_if_open(page)
        self.wait_qad_shell_ready(page)

        dropdown_input = page.locator("#workspaceListDropdown .k-input")
        current_domain = dropdown_input.inner_text(timeout=10000).strip()

        if current_domain == domain_name:
            LOGGER.info("Already in domain: %s", domain_name)
            return

        LOGGER.info("Switching domain: %s -> %s", current_domain, domain_name)

        for attempt in range(1, 4):
            try:
                dropdown_input.click(timeout=10000)
                option = page.get_by_role("option", name=domain_name, exact=True)
                option.wait_for(state="visible", timeout=10000)
                option.click(timeout=10000)
                break
            except Exception as exc:
                LOGGER.warning("Domain selection attempt %d failed: %s", attempt, exc)
                page.keyboard.press("Escape")
                page.wait_for_timeout(700)
        else:
            raise QADSessionError(f"Failed to select QAD domain: {domain_name}")

        confirm_btn = page.locator("#qModalDialogConfirm")
        try:
            confirm_btn.wait_for(state="visible", timeout=8000)
            try:
                with page.expect_navigation(wait_until="domcontentloaded", timeout=60000):
                    confirm_btn.click(timeout=10000)
            except Exception:
                confirm_btn.click(timeout=10000)
        except PlaywrightTimeoutError:
            pass  # no confirmation dialog for this domain switch

        page.locator("#workspaceListDropdown .k-input").filter(
            has_text=domain_name
        ).wait_for(state="visible", timeout=60000)

        self.wait_qad_shell_ready(page)
        LOGGER.info("Switched to domain: %s", domain_name)

    # ------------------------------------------------------------------
    # Inbox helpers
    # ------------------------------------------------------------------

    def open_inbox(self, page: Page) -> None:
        page.locator("#inboxButton").wait_for(state="visible", timeout=10000)
        inbox_dialog = page.locator("#inboxDialog")
        if not inbox_dialog.is_visible():
            page.locator("#inboxButton").click()
            inbox_dialog.wait_for(state="visible", timeout=10000)
        notifications_tab = page.locator("#inboxTab li").filter(has_text="Notifications")
        notifications_tab.wait_for(state="visible", timeout=5000)
        notifications_tab.click()
        page.locator("#notificationsPane").wait_for(state="visible", timeout=5000)
        LOGGER.info("Inbox opened on Notifications tab")

    def poll_inbox_for_download(
        self,
        page: Page,
        filename: str,
        output_dir: Path,
        poll_interval_sec: int = 30,
        max_minutes: int = 10,
    ) -> Path:
        LOGGER.info("Polling inbox for file matching: %s", filename)
        output_dir.mkdir(parents=True, exist_ok=True)

        deadline = time.time() + max_minutes * 60
        attempt = 0

        while time.time() < deadline:
            if attempt > 0:
                page.locator("#inboxRefresh").click()
                page.wait_for_timeout(3000)

            links = page.locator(f"#notificationsPane a[href*='{filename}']")
            count = links.count()
            remaining = int(deadline - time.time())
            LOGGER.info(
                "  inbox check %d: %d match(es) (%ds remaining)", attempt + 1, count, remaining
            )

            if count > 0:
                href = links.first.get_attribute("href")
                LOGGER.info("File ready: %s", href)

                if "/clouderp/" in page.url:
                    base_url = page.url.split("#")[0].split("/clouderp/")[0] + "/clouderp/"
                else:
                    base_url = page.url.split("?")[0].rsplit("/", 1)[0] + "/"

                full_url = base_url + href
                response = page.request.get(full_url)
                if not response.ok:
                    raise QADFileDownloadError(
                        f"Inbox download request failed: {response.status} {response.status_text}"
                    )

                actual_filename = (
                    href.split("fileName=")[-1] if "fileName=" in href else "download.xlsx"
                )
                out_path = output_dir / actual_filename
                out_path.write_bytes(response.body())
                LOGGER.info("Downloaded to: %s", out_path)
                return out_path

            page.wait_for_timeout(poll_interval_sec * 1000)
            attempt += 1

        raise QADFileDownloadError(
            f"File matching '{filename}' not found in inbox after {max_minutes} minutes"
        )

    # ------------------------------------------------------------------
    # Export frame helper
    # ------------------------------------------------------------------

    def get_export_frame(self, page: Page, timeout_ms: int = 20000):
        deadline = time.time() + timeout_ms / 1000
        last_log = 0.0

        while time.time() < deadline:
            now = time.time()
            if now - last_log >= 5:
                LOGGER.debug("Waiting for export frame (%d frames active)", len(page.frames))
                last_log = now

            for frame in page.frames:
                try:
                    if frame.query_selector("#browseExportDialog_fileNameInput") is not None:
                        LOGGER.info("Export frame found: %s", frame.url)
                        return frame
                except Exception:
                    continue

            page.wait_for_timeout(500)

        raise QADFileDownloadError(f"Export dialog iframe not found within {timeout_ms}ms")

    # ------------------------------------------------------------------
    # Filter row helpers (all static — no self state needed)
    # ------------------------------------------------------------------

    @staticmethod
    def wait_clickable(locator: Locator) -> Locator:
        locator.wait_for(state="visible", timeout=10000)
        expect(locator).to_be_enabled(timeout=10000)
        locator.click(trial=True)
        return locator

    @staticmethod
    def select_kendo_option(dropdown: Locator, option_text: str) -> None:
        page = dropdown.page
        QADReportDownloader.wait_clickable(dropdown).click()
        option = page.get_by_role("option", name=option_text, exact=True)
        option.wait_for(state="visible", timeout=10000)
        option.click(timeout=10000)

    @staticmethod
    def get_row(container: Locator, seq: int) -> Locator:
        return container.locator(f'tr[data-seq="{seq}"]')

    @staticmethod
    def get_field_dropdown(row: Locator, seq: int) -> Locator:
        return row.locator(f"#scFieldList_{seq}").locator("xpath=..").locator(".k-input")

    @staticmethod
    def get_operator_dropdown(row: Locator, seq: int) -> Locator:
        return row.locator(f"#scCondList_{seq}").locator("xpath=..").locator(".k-input")

    @staticmethod
    def get_value1_input(row: Locator, seq: int) -> Locator:
        string_loc = row.locator(f"#scString1_{seq}")
        decimal_loc = (
            row.locator(f"#scDecimal1_{seq}").locator("xpath=..").locator("input.k-formatted-value")
        )
        integer_loc = (
            row.locator(f"#scInteger1_{seq}").locator("xpath=..").locator("input.k-formatted-value")
        )
        candidates = string_loc.or_(decimal_loc).or_(integer_loc)
        candidates.first.wait_for(state="visible", timeout=10000)
        return candidates.first

    @staticmethod
    def get_value2_input(row: Locator, seq: int) -> Locator:
        string_loc = row.locator(f"#scString2_{seq}")
        decimal_loc = (
            row.locator(f"#scDecimal2_{seq}").locator("xpath=..").locator("input.k-formatted-value")
        )
        integer_loc = (
            row.locator(f"#scInteger2_{seq}").locator("xpath=..").locator("input.k-formatted-value")
        )
        candidates = string_loc.or_(decimal_loc).or_(integer_loc)
        candidates.first.wait_for(state="visible", timeout=10000)
        return candidates.first

    @staticmethod
    def fill_value_inputs(
        row: Locator,
        seq: int,
        value1: str,
        value2: str,
        operator: str,
        numeric: bool = False,
    ) -> None:
        input1 = QADReportDownloader.get_value1_input(row, seq)
        QADReportDownloader.wait_clickable(input1)
        if numeric:
            input1.click()
            input1.press("Control+A")
            input1.type(value1, delay=100)
            input1.press("Tab")
        else:
            input1.fill(value1)
            input1.press("Tab")

        if operator.lower() in {"range", "rg"} and value2:
            input2 = QADReportDownloader.get_value2_input(row, seq)
            QADReportDownloader.wait_clickable(input2)
            if numeric:
                input2.click()
                input2.press("Control+A")
                input2.type(value2, delay=100)
                input2.press("Tab")
            else:
                input2.fill(value2)
                input2.press("Tab")

    def apply_filters(self, container: Locator, filters: list[dict[str, Any]]) -> None:
        for i, f in enumerate(filters, start=1):
            row = self.get_row(container, i)
            row.wait_for(state="visible", timeout=10000)
            self.select_kendo_option(self.get_field_dropdown(row, i), f["field_name"])
            self.select_kendo_option(self.get_operator_dropdown(row, i), f["operator"])
            self.fill_value_inputs(
                row,
                i,
                f.get("value1", ""),
                f.get("value2", ""),
                f["operator"],
                bool(f.get("numeric", False)),
            )
            if i < len(filters):
                add_btn = container.locator("#btnAddSearchCond").last
                self.wait_clickable(add_btn).click()

    # ------------------------------------------------------------------
    # Export helper
    # ------------------------------------------------------------------

    def export_data(
        self,
        page: Page,
        filename: str,
        excel: bool = False,
        timeout_ms: int = 20000,
    ) -> None:
        page.locator("#qMoreToolbarButton").wait_for(state="visible", timeout=10000)
        page.locator("#qMoreToolbarButton").click(force=True)
        page.wait_for_timeout(5000)

        page.locator("#browseExportButton").wait_for(state="visible", timeout=10000)
        page.locator("#browseExportButton").click(force=True)
        page.wait_for_timeout(5000)

        frame = self.get_export_frame(page, timeout_ms=timeout_ms)

        file_input = frame.locator("#browseExportDialog_fileNameInput")
        file_input.wait_for(state="visible", timeout=10000)
        file_input.fill("")
        file_input.type(filename, delay=50)
        file_input.press("Tab")

        if excel:
            file_type_dropdown = (
                frame.locator("#browseExportDialog_fileTypeInput")
                .locator("xpath=..")
                .locator(".k-input")
            )
            self.wait_clickable(file_type_dropdown).click()
            file_type_option = frame.locator(
                "#browseExportDialog_fileTypeInput_listbox li", has_text="Excel (.xlsx)"
            )
            file_type_option.wait_for(state="visible", timeout=10000)
            file_type_option.click()

        frame.locator("#browseExportBtnExport").click(force=True)
        LOGGER.info("Export submitted: %s", filename)

    # ------------------------------------------------------------------
    # Config resolution helpers
    # ------------------------------------------------------------------

    def _resolve_report_url(
        self, source_options: dict[str, str], qad_settings: dict[str, str]
    ) -> str:
        url = source_options.get("report_url", "").strip()
        if url:
            return url
        key = source_options.get("report_url_key", "").strip()
        if key:
            url = (qad_settings or {}).get(key, "").strip()
            if url:
                return url
        raise QADFileDownloadError(
            "Report URL not configured. Set options.report_url or options.report_url_key "
            "pointing to a key in qad_settings (e.g. backlog_url, gl_transaction_url, revenue_url)."
        )

    @staticmethod
    def _resolve_filters(
        source_options: dict[str, str], reporting_yyyymm: str
    ) -> list[dict[str, Any]]:
        raw = source_options.get("filters", "").strip()
        if not raw:
            return []
        try:
            filters: list[dict[str, Any]] = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise QADFileDownloadError(
                f"Invalid JSON in options.filters: {exc}"
            ) from exc
        if reporting_yyyymm:
            for f in filters:
                for key in ("value1", "value2"):
                    if isinstance(f.get(key), str):
                        f[key] = f[key].replace("{yyyymm}", reporting_yyyymm)
        return filters

    # ------------------------------------------------------------------
    # Page-load wait (per report type)
    # ------------------------------------------------------------------

    def _wait_for_report_page(
        self,
        page: Page,
        report_type: str,
        page_loading_timeout_ms: int,
    ) -> None:
        if report_type == "gl_transaction":
            container = page.locator("#browseAdvanceSearchPopup")
            container.wait_for(state="visible", timeout=page_loading_timeout_ms)
            try:
                clear_btn = page.locator("#btnSearchClearAll")
                clear_btn.wait_for(state="visible", timeout=3000)
                clear_btn.click()
                LOGGER.info("Cleared existing GL transaction search filters")
            except Exception:
                pass
        else:
            # backlog and revenue: quick-search bar → click advance search to open popup
            quick_search = page.locator("#tbQuickSearch_BrowseDataGrid")
            quick_search.wait_for(state="visible", timeout=page_loading_timeout_ms)
            expect(quick_search).to_be_enabled(timeout=page_loading_timeout_ms)
            quick_search.click(trial=True)

            advance_btn = page.locator("#btnSearchAdvance")
            advance_btn.wait_for(state="visible", timeout=20000)
            expect(advance_btn).to_be_enabled(timeout=10000)
            advance_btn.click(trial=True)
            advance_btn.click()
            LOGGER.info("Advanced search popup opened for %s", report_type)

    # ------------------------------------------------------------------
    # Post-search wait (per report type)
    # ------------------------------------------------------------------

    def _wait_for_search_complete(
        self,
        page: Page,
        report_type: str,
        post_search_wait_ms: int,
    ) -> None:
        if report_type == "revenue":
            search_ready = page.locator("#btnBrowseSearch")
            try:
                search_ready.wait_for(state="visible", timeout=post_search_wait_ms)
                LOGGER.info("Revenue search complete (btnBrowseSearch visible)")
            except PlaywrightTimeoutError:
                LOGGER.warning(
                    "Revenue search ready indicator timed out after %dms; proceeding",
                    post_search_wait_ms,
                )
        else:
            wait_sec = max(post_search_wait_ms / 1000, 5)
            LOGGER.info("Waiting %.0fs for %s search results", wait_sec, report_type)
            page.wait_for_timeout(int(wait_sec * 1000))
        
        try:
            self.wait_for_grid_ready(page, timeout_ms=post_search_wait_ms)
        except PlaywrightTimeoutError:
            LOGGER.warning(
                "Grid ready indicator timed out after %dms; proceeding",
                post_search_wait_ms,
            )

    # ------------------------------------------------------------------
    # Core download implementation
    # ------------------------------------------------------------------

    def _download_one_file(
        self,
        page: Page,
        config: DownloadConfig,
        qad_settings: dict[str, str],
    ) -> DownloadResult:
        t0 = time.time()
        source_options = dict(config.options or {})
        dest = self._dest_path_for(config)

        info_log_path = _ensure_info_file_logging(config)
        LOGGER.info("QAD report logger file: %s", info_log_path)

        try:
            if not self._is_logged_in(page):
                self.do_login(page)

            report_type = source_options.get("report_type", "").strip()
            if not report_type:
                raise QADFileDownloadError(
                    "options.report_type is required (backlog | gl_transaction | revenue)."
                )

            domain = source_options.get("domain", "").strip()
            filename_prefix = (
                source_options.get("filename_prefix", "").strip() or config.file_key
            )
            reporting_yyyymm = source_options.get("reporting_yyyymm", "").strip()
            excel = report_type == "gl_transaction" or (
                source_options.get("export_as_excel", "").lower() == "true"
            )

            report_url = self._resolve_report_url(source_options, qad_settings)
            filters = self._resolve_filters(source_options, reporting_yyyymm)

            page_loading_timeout_ms = self._resolve_timeout_ms(
                config, qad_settings, "page_loading_timeout_seconds", fallback_seconds=120
            )
            export_wait_timeout_ms = self._resolve_timeout_ms(
                config, qad_settings, "export_wait_timeout_seconds", fallback_seconds=60
            )
            post_search_wait_ms = self._resolve_timeout_ms(
                config, qad_settings, "post_search_wait_seconds", fallback_seconds=90
            )
            inbox_poll_minutes = int(
                source_options.get("inbox_poll_minutes")
                or (qad_settings or {}).get("inbox_poll_minutes")
                or 10
            )

            run_id = datetime.now().strftime("%Y%m%d%H%M")
            export_filename = f"{filename_prefix}_{run_id}"

            if domain:
                self.go_to_domain(page, domain)

            LOGGER.info("Navigating to %s report URL", report_type)
            page.goto(report_url, wait_until="domcontentloaded", timeout=page_loading_timeout_ms)

            self._wait_for_report_page(page, report_type, page_loading_timeout_ms)

            container = page.locator("#browseAdvanceSearchPopup")
            if filters:
                self.apply_filters(container, filters)

            search_btn = container.locator("#btnSaveSearchCond")
            self.wait_clickable(search_btn).click()
            LOGGER.info("Search submitted for %s", config.file_key)

            self._wait_for_search_complete(page, report_type, post_search_wait_ms)

            download_dir = Path(self._session_defaults["download_dir"])
            self.export_data(
                page, export_filename, excel=excel, timeout_ms=export_wait_timeout_ms
            )

            self.open_inbox(page)
            downloaded_path = self.poll_inbox_for_download(
                page,
                export_filename,
                download_dir,
                max_minutes=inbox_poll_minutes,
            )

            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                dest.unlink()
            shutil.move(str(downloaded_path), str(dest))

            if not dest.exists() or dest.stat().st_size <= 0:
                raise QADFileDownloadError(
                    "Destination file missing or empty after moving from inbox staging."
                )

            size = dest.stat().st_size
            sha = sha256_file(str(dest))
            LOGGER.info("Report downloaded: %s (%d bytes)", config.file_key, size)

            return DownloadResult(
                file_key=config.file_key,
                dest_filename=config.dest_filename,
                status="downloaded",
                source_type=self.source_type,
                dest_path=str(dest),
                size_bytes=size,
                sha256=sha,
                duration_seconds=round(time.time() - t0, 3),
            )

        except QADSessionError:
            raise  # let download_many propagate session errors to stop the batch
        except Exception as exc:
            LOGGER.error("QAD report download failed for %s: %s", config.file_key, exc)
            return self._failed_result(config, t0, str(exc))

    # ------------------------------------------------------------------
    # Batch entry point — injects reporting_yyyymm from month arg
    # ------------------------------------------------------------------

    @classmethod
    def download_many(
        cls,
        configs: list[DownloadConfig],
        month: str | date | None = None,
        qad_settings: dict[str, str] | None = None,
    ) -> list[DownloadResult]:
        if month and configs:
            if hasattr(month, "strftime"):
                yyyymm = month.strftime("%Y%m")
            else:
                yyyymm = str(month).replace("-", "")[:6]

            for cfg in configs:
                opts = dict(cfg.options or {})
                if not opts.get("reporting_yyyymm"):
                    opts["reporting_yyyymm"] = yyyymm
                    cfg.options = opts

        return super().download_many(configs, month=month, qad_settings=qad_settings)
