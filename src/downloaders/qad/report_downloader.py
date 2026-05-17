"""
QADReportDownloader — orchestrates QAD browse-report downloads.

This module is intentionally thin.  All UI interaction details live in the
helper modules (waits, domains, filters, export, inbox).  Report-specific
configuration (URLs, page anchors, filter definitions) lives in report_specs.
All timeout values come from timeouts.QADTimeouts.

Required DownloadConfig.options keys:
  report_type          revenue | backlog | gl_transaction
  domain               e.g. "HSIOUSA, 6011"
  filename_prefix      e.g. "HSIOUSA_BACKLOG"
  reporting_yyyymm     e.g. "202604"  (injected by download_many when month= given)

Optional timeout overrides (seconds unless noted):
  timeout_page_load_seconds  timeout_search_seconds  timeout_export_seconds
  timeout_inbox_minutes      timeout_inbox_poll_seconds

Optional URL override:
  report_url           explicit report URL (bypasses qad_settings lookup)
  report_url_key       qad_settings key to use instead of spec.url_option_key
"""
from __future__ import annotations

import logging
import shutil
import time
from datetime import date, datetime
from pathlib import Path

from playwright.sync_api import Page

from src.download_contracts import DownloadConfig, DownloadResult
from src.downloaders.qad.domains import go_to_domain
from src.downloaders.qad.downloader import QADDownloader
from src.downloaders.qad.exceptions import QADFileDownloadError, QADSessionError
from src.downloaders.qad.export import export_report
from src.downloaders.qad.filters import (
    apply_filters,
    clear_filters_if_available,
    open_advanced_search,
    submit_search,
)
from src.downloaders.qad.inbox import open_inbox, poll_inbox_for_download
from src.downloaders.qad.report_specs import QADReportSpec, resolve_report_spec
from src.downloaders.qad.timeouts import QADTimeouts, resolve_timeouts
from src.downloaders.qad.waits import wait_no_qad_loading, wait_page_anchor
from src.utils import sha256_file

LOGGER = logging.getLogger(__name__)
_INFO_LOG_FILENAME = "qad_report_downloader_info.log"


def _ensure_info_file_logging(config: DownloadConfig) -> Path:
    """
    Attach a file handler to the ``src.downloaders.qad`` package logger so
    that INFO-level messages from all qad.* sub-modules are persisted to disk.

    Idempotent: a second call with the same destination is a no-op.
    """
    options = dict(config.options or {})
    log_path_str = str(options.get("log_path", "")).strip()
    log_file = (
        Path(log_path_str) if log_path_str else Path(config.dest_dir) / _INFO_LOG_FILENAME
    )
    log_file.parent.mkdir(parents=True, exist_ok=True)

    # Attach to the package logger so all qad.* module loggers propagate here.
    pkg_logger = logging.getLogger("src.downloaders.qad")
    target = log_file.resolve()

    for handler in pkg_logger.handlers:
        if isinstance(handler, logging.FileHandler):
            try:
                if Path(handler.baseFilename).resolve() == target:
                    pkg_logger.setLevel(logging.INFO)
                    return log_file
            except Exception:
                continue

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    )
    pkg_logger.addHandler(file_handler)
    pkg_logger.setLevel(logging.INFO)
    return log_file


class QADReportDownloader(QADDownloader):
    """
    Orchestrates QAD browse-report downloads.

    Flow per DownloadConfig:
      login → domain switch → page load → filter → search →
      export → inbox poll → file save → DownloadResult

    Report-specific details (URL key, anchor, filters) come from QADReportSpec.
    Timeout values come from QADTimeouts.
    UI interactions are delegated to waits / domains / filters / export / inbox.
    """

    source_type = "qad_report"

    # ------------------------------------------------------------------
    # Core download — one file per DownloadConfig
    # ------------------------------------------------------------------

    def _download_one_file(
        self,
        page: Page,
        config: DownloadConfig,
        qad_settings: dict[str, str],
    ) -> DownloadResult:
        t0 = time.time()
        dest = self._dest_path_for(config)
        log_file = _ensure_info_file_logging(config)
        LOGGER.info("Log file: %s", log_file)

        try:
            if not self._is_logged_in(page):
                self.do_login(page)
            LOGGER.info("Login confirmed for %s", config.file_key)

            timeouts = resolve_timeouts(config, qad_settings)
            options = dict(config.options or {})
            month = options.get("reporting_yyyymm", "").strip()
            spec = resolve_report_spec(config, month=month)

            result_path = self._run_report_download(
                page=page,
                config=config,
                spec=spec,
                timeouts=timeouts,
                qad_settings=qad_settings,
            )

            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                dest.unlink()
            shutil.move(str(result_path), str(dest))

            if not dest.exists() or dest.stat().st_size <= 0:
                raise QADFileDownloadError(
                    "Destination file missing or empty after move from inbox staging."
                )

            size = dest.stat().st_size
            sha = sha256_file(str(dest))
            LOGGER.info("File saved: %s (%d bytes)", config.file_key, size)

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
            raise  # propagate so download_many can abort the batch
        except Exception as exc:
            LOGGER.error(
                "Download failed for %s (type=%s, url=%s): %s",
                config.file_key,
                (config.options or {}).get("report_type", "?"),
                page.url,
                exc,
            )
            # Only screenshot on the final retry attempt to avoid producing
            # one screenshot per attempt for the same file.
            if (config.options or {}).get("_is_final_attempt", True):
                self._try_capture_screenshot(page, config)
            return self._failed_result(config, t0, str(exc))

    # ------------------------------------------------------------------
    # Report flow — called by _download_one_file
    # ------------------------------------------------------------------

    def _run_report_download(
        self,
        page: Page,
        config: DownloadConfig,
        spec: QADReportSpec,
        timeouts: QADTimeouts,
        qad_settings: dict[str, str],
    ) -> Path:
        options = dict(config.options or {})
        domain = options.get("domain", "").strip()
        filename_prefix = options.get("filename_prefix", "").strip() or config.file_key
        run_id = datetime.now().strftime("%Y%m%d%H%M")
        export_filename = f"{filename_prefix}_{run_id}"
        report_url = self._resolve_report_url(options, qad_settings, spec)
        download_dir = Path(self._session_defaults["download_dir"])

        if domain and not options.get("_skip_domain_switch"):
            LOGGER.info("Switching to domain: %s", domain)
            go_to_domain(page, domain, timeouts)
        elif domain:
            LOGGER.info(
                "Skipping per-file domain switch (already switched on this tab): %s",
                domain,
            )

        LOGGER.info("Opening report URL: %s", report_url)
        page.goto(report_url, wait_until="domcontentloaded", timeout=timeouts.page_load)
        LOGGER.info("Wait for Page To Load report URL: %s and anchor %s", report_url,spec.page_anchor_selector)
        pass
        wait_page_anchor(page, spec.page_anchor_selector, timeouts)
        wait_no_qad_loading(page, timeouts.page_load)

        # Open the popup FIRST — #btnSearchClearAll lives inside it, so
        # clearing before the popup is visible silently no-ops and leaves
        # stale rows from the previous session.  open_advanced_search()
        # handles both the auto-opened case and the click-to-open case.
        container = open_advanced_search(page, timeouts)

        if spec.clear_filters:
            clear_filters_if_available(container, timeouts)

        LOGGER.info("Applying %d filter(s) for %s", len(spec.filters), spec.report_type)
        apply_filters(container, spec.filters, timeouts)

        LOGGER.info("Submitting search.")
        submit_search(page, container, timeouts)

        LOGGER.info("Starting export: %s", export_filename)
        export_report(page, export_filename, timeouts, excel=spec.excel_export)

        LOGGER.info("Opening inbox to poll for download.")
        open_inbox(page, timeouts)
        return poll_inbox_for_download(page, export_filename, download_dir, timeouts)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _resolve_report_url(
        options: dict[str, str],
        qad_settings: dict[str, str],
        spec: QADReportSpec,
    ) -> str:
        """Return the report URL from options, falling back to qad_settings via spec key."""
        url = options.get("report_url", "").strip()
        if url:
            return url
        key = options.get("report_url_key", spec.url_option_key).strip()
        if key:
            url = (qad_settings or {}).get(key, "").strip()
            if url:
                return url
        raise QADFileDownloadError(
            f"Report URL not found. Set options.report_url or ensure "
            f"qad_settings['{key}'] is defined."
        )

    def _try_capture_screenshot(self, page: Page, config: DownloadConfig) -> None:
        """Capture a screenshot on failure; silently ignore screenshot errors."""
        try:
            dest_dir = Path(config.dest_dir)
            dest_dir.mkdir(parents=True, exist_ok=True)
            screenshot_path = dest_dir / f"error_{config.file_key}_{int(time.time())}.png"
            page.screenshot(path=str(screenshot_path))
            LOGGER.info("Error screenshot saved: %s", screenshot_path)
        except Exception as exc:
            LOGGER.debug("Screenshot capture failed: %s", exc)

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
            yyyymm = (
                month.strftime("%Y%m")
                if hasattr(month, "strftime")
                else str(month).replace("-", "")[:6]
            )
            for cfg in configs:
                opts = dict(cfg.options or {})
                if not opts.get("reporting_yyyymm"):
                    opts["reporting_yyyymm"] = yyyymm
                    cfg.options = opts

        return super().download_many(configs, month=month, qad_settings=qad_settings)
