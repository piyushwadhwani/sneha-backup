from __future__ import annotations

from datetime import date
import logging
import os
import shutil
import time
from pathlib import Path

from src.download_contracts import BaseDownloader, DownloadResult
from src.download_contracts import DownloadConfig
from src.downloaders.qad.exceptions import (
    QADFileDownloadError,
    QADLoginError,
    QADSessionError,
)
from src.utils import sha256_file

LOGGER = logging.getLogger(__name__)


class QADDownloader(BaseDownloader):
    source_type = "qad_playwright"

    def __init__(self, config: DownloadConfig):
        super().__init__(config)
        self._logged_in = False
        self._session_defaults: dict[str, str | int | bool | Path | None] = {}

    def _option(self, name: str, default: str | None = None) -> str | None:
        """Read a setting from the source-row options dict."""
        value = (self.config.options or {}).get(name)
        if value is None:
            return default
        text = str(value).strip()
        return text if text else default

    @staticmethod
    def _option_for(config: DownloadConfig, name: str, default: str | None = None) -> str | None:
        value = (config.options or {}).get(name)
        if value is None:
            return default
        text = str(value).strip()
        return text if text else default

    @staticmethod
    def _dest_path_for(config: DownloadConfig) -> Path:
        return Path(config.dest_dir) / config.dest_filename

    @staticmethod
    def _failed_result(
        config: DownloadConfig,
        t0: float,
        error: str,
        note: str | None = None,
    ) -> DownloadResult:
        return DownloadResult(
            file_key=config.file_key,
            dest_filename=config.dest_filename,
            status="failed",
            source_type=QADDownloader.source_type,
            dest_path=str(QADDownloader._dest_path_for(config)),
            size_bytes=None,
            sha256=None,
            duration_seconds=round(time.time() - t0, 3),
            error=error,
            note=note,
        )

    @staticmethod
    def _resolve_timeout_ms(
        config: DownloadConfig,
        qad_settings: dict[str, str],
        key: str,
        fallback_seconds: int,
    ) -> int:
        timeout_text = QADDownloader._option_for(config, key)
        if timeout_text is None:
            timeout_text = (qad_settings.get(key, "") or "").strip()
        if timeout_text:
            try:
                timeout_seconds = int(float(timeout_text))
            except ValueError as exc:
                raise ValueError(f"QAD option '{key}' must be a numeric value.") from exc
        else:
            timeout_seconds = fallback_seconds
        if timeout_seconds <= 0:
            timeout_seconds = fallback_seconds
        return int(timeout_seconds * 1000)

    def _qad_get_password(self, config: DownloadConfig, qad_settings: dict[str, str]) -> str:
        """Read QAD password from the configured env var with global fallback."""
        from src.downloaders.qad.settings import resolve_password_env
        env_var = resolve_password_env(
            config_password_env=config.password_env,
            qad_settings=qad_settings,
        )
        if not env_var:
            raise ValueError(
                f"No password_env configured for '{config.file_key}'. "
                "Set password_env in Download Sources or qad_settings.password_env in settings.xlsx."
            )
        password = os.environ.get(env_var)
        if not password:
            raise EnvironmentError(
                f"Environment variable '{env_var}' is not set or is empty.\n"
                f"  Windows:  set {env_var}=yourpassword\n"
                f"  Mac/Linux: export {env_var}=yourpassword"
            )
        return password

    def _wait_for_manual_login(
        self,
        page,
        timeout_ms: int,
        post_login_url_contains: str | None,
        export_url: str | None,
        initial_url: str,
    ) -> None:
        start = time.time()
        deadline = start + (timeout_ms / 1000.0)
        allow_fallback_after = start + 5.0

        while time.time() < deadline:
            current_url = page.url or ""
            if post_login_url_contains and post_login_url_contains in current_url:
                return
            if export_url and export_url in current_url:
                return
            if current_url and current_url != initial_url:
                return

            try:
                page.wait_for_load_state("networkidle", timeout=1000)
                if not post_login_url_contains and not export_url and time.time() >= allow_fallback_after:
                    # Fallback for unknown QAD flows: if no explicit URL hints are configured,
                    # allow headed sessions to continue after user interaction settles.
                    return
            except Exception:
                page.wait_for_timeout(500)

        raise TimeoutError(
            "Timed out while waiting for manual QAD login to complete. "
            "Set options.post_login_url_contains or options.export_url to make login detection reliable."
        )

    def _is_logged_in(self, page) -> bool:
        post_login_url_contains = self._session_defaults.get("post_login_url_contains")
        user_menu_selector = self._session_defaults.get("user_menu_selector")

        try:
            current_url = page.url or ""
        except Exception:
            return False

        if user_menu_selector:
            try:
                if page.locator(str(user_menu_selector)).count() > 0:
                    return True
            except Exception:
                pass

        if post_login_url_contains and str(post_login_url_contains) in current_url:
            return True

        return False

    def do_login(self, page, config: DownloadConfig, qad_settings: dict[str, str]) -> None:
        """Idempotent login helper for shared-session mode."""
        from src.downloaders.qad.settings import resolve_username_env

        if self._logged_in and self._is_logged_in(page):
            return

        timeout_ms = int(self._session_defaults["login_timeout_ms"])
        headless = bool(self._session_defaults["headless"])
        login_url = str(self._session_defaults["login_url"])
        export_url = self._session_defaults.get("export_url")
        post_login_url_contains = self._session_defaults.get("post_login_url_contains")
        username_selector = self._session_defaults.get("username_selector")
        password_selector = self._session_defaults.get("password_selector")
        submit_selector = self._session_defaults.get("submit_selector")

        if self._is_logged_in(page):
            self._logged_in = True
            return

        try:
            page.goto(login_url, wait_until="domcontentloaded", timeout=timeout_ms)
        except Exception as exc:
            raise QADLoginError(f"Could not open QAD login URL: {exc}") from exc

        initial_url = page.url or login_url

        if username_selector or password_selector:
            if not (username_selector and password_selector):
                raise QADLoginError(
                    "Both username_selector and password_selector are required for automated login."
                )

            try:
                user_exists = page.locator(str(username_selector)).count() > 0
                pass_exists = page.locator(str(password_selector)).count() > 0
            except Exception as exc:
                raise QADLoginError(f"Could not locate QAD login fields: {exc}") from exc

            if not (user_exists and pass_exists):
                if headless:
                    raise QADLoginError(
                        "Configured QAD login selectors were not found in headless mode."
                    )
                self._wait_for_manual_login(
                    page,
                    timeout_ms=timeout_ms,
                    post_login_url_contains=str(post_login_url_contains) if post_login_url_contains else None,
                    export_url=str(export_url) if export_url else None,
                    initial_url=initial_url,
                )
            else:
                username_env_name = resolve_username_env(dict(config.options or {}), qad_settings)
                username = os.environ.get(username_env_name, "").strip() or (config.username or "").strip()
                if not username:
                    raise QADLoginError(
                        "QAD username is missing. Set username, options.username_env, "
                        "or qad_settings.username_env."
                    )

                password = self._qad_get_password(config, qad_settings)
                page.locator(str(username_selector)).first.fill(username)
                page.locator(str(password_selector)).first.fill(password)
                if submit_selector:
                    page.locator(str(submit_selector)).first.click()
                else:
                    page.locator(str(password_selector)).first.press("Enter")

                self._wait_for_manual_login(
                    page,
                    timeout_ms=timeout_ms,
                    post_login_url_contains=str(post_login_url_contains) if post_login_url_contains else None,
                    export_url=str(export_url) if export_url else None,
                    initial_url=initial_url,
                )
        else:
            if headless:
                raise QADLoginError(
                    "Headless QAD login requires selectors for username/password."
                )
            self._wait_for_manual_login(
                page,
                timeout_ms=timeout_ms,
                post_login_url_contains=str(post_login_url_contains) if post_login_url_contains else None,
                export_url=str(export_url) if export_url else None,
                initial_url=initial_url,
            )

        if not self._is_logged_in(page):
            raise QADLoginError(
                "Shared QAD login did not reach an authenticated page. "
                "Set post_login_url_contains or user_menu_selector to improve detection."
            )

        self._logged_in = True

    def _open_context(self, reference_config: DownloadConfig, qad_settings: dict[str, str], playwright):
        from src.downloaders.qad.settings import (
            get_qad_setting,
            resolve_browser_channel,
            resolve_download_dir,
            resolve_headless,
            resolve_profile_dir,
            resolve_qad_url,
        )

        source_options = dict(reference_config.options or {})

        login_url = resolve_qad_url(
            source_host=reference_config.host,
            source_options=source_options,
            qad_settings=qad_settings,
        )
        if not login_url:
            raise QADSessionError(
                "QAD login URL is missing. Set host/options.login_url or qad_settings.qad_url."
            )

        profile_dir = resolve_profile_dir(source_options, qad_settings)
        download_dir = resolve_download_dir(source_options, qad_settings)
        headless = resolve_headless(source_options, qad_settings)
        browser_channel = resolve_browser_channel(source_options, qad_settings)

        login_timeout_ms = self._resolve_timeout_ms(
            reference_config,
            qad_settings,
            "login_timeout_seconds",
            fallback_seconds=max(reference_config.timeout_seconds, 180),
        )
        download_timeout_ms = self._resolve_timeout_ms(
            reference_config,
            qad_settings,
            "download_timeout_seconds",
            fallback_seconds=max(reference_config.timeout_seconds, 120),
        )

        self._session_defaults = {
            "login_url": login_url,
            "export_url": get_qad_setting("export_url", source_options, qad_settings),
            "username_selector": get_qad_setting("username_selector", source_options, qad_settings),
            "password_selector": get_qad_setting("password_selector", source_options, qad_settings),
            "submit_selector": get_qad_setting("submit_selector", source_options, qad_settings),
            "post_login_url_contains": get_qad_setting(
                "post_login_url_contains", source_options, qad_settings
            ),
            "user_menu_selector": get_qad_setting("user_menu_selector", source_options, qad_settings),
            "headless": headless,
            "profile_dir": profile_dir,
            "download_dir": download_dir,
            "login_timeout_ms": login_timeout_ms,
            "download_timeout_ms": download_timeout_ms,
        }

        profile_dir.mkdir(parents=True, exist_ok=True)
        download_dir.mkdir(parents=True, exist_ok=True)

        lock_path = profile_dir.parent / ".lock"
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
        except FileExistsError as exc:
            raise QADSessionError(
                "QAD Chrome profile appears to be in use. Close other automation/browser sessions "
                "or remove the stale lock file."
            ) from exc

        try:
            context = playwright.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                channel=browser_channel if browser_channel != "chromium" else None,
                headless=bool(headless),
                accept_downloads=True,
                downloads_path=str(download_dir),
            )
        except Exception as exc:
            try:
                lock_path.unlink()
            except Exception:
                pass
            raise QADSessionError(
                "Failed to launch Chromium for QAD automation. "
                "Run: python -m playwright install chromium"
            ) from exc

        page = context.pages[0] if context.pages else context.new_page()
        return context, page, lock_path

    def _download_one_file(
        self,
        page,
        config: DownloadConfig,
        qad_settings: dict[str, str],
    ) -> DownloadResult:
        from src.downloaders.qad.settings import get_qad_setting, resolve_qad_url

        t0 = time.time()
        source_options = dict(config.options or {})
        dest = self._dest_path_for(config)

        try:
            if not self._is_logged_in(page):
                self.do_login(page, config, qad_settings)

            file_url = resolve_qad_url(
                source_host=config.host,
                source_options=source_options,
                qad_settings=qad_settings,
            )
            export_url = get_qad_setting("export_url", source_options, qad_settings)
            export_button_selector = get_qad_setting("export_button_selector", source_options, qad_settings)
            download_button_selector = get_qad_setting("download_button_selector", source_options, qad_settings)
            timeout_ms = self._resolve_timeout_ms(
                config,
                qad_settings,
                "download_timeout_seconds",
                fallback_seconds=max(config.timeout_seconds, 120),
            )
            download_dir = Path(self._session_defaults["download_dir"])

            # Prefer a file-level export URL; otherwise use configured login/host URL.
            target_url = export_url or file_url
            if target_url:
                page.goto(str(target_url), wait_until="domcontentloaded", timeout=timeout_ms)

            if export_button_selector:
                page.locator(str(export_button_selector)).first.click(timeout=timeout_ms)

            if not download_button_selector:
                raise QADFileDownloadError(
                    "Missing download_button_selector for QAD file. "
                    "Set options.download_button_selector or qad_settings.download_button_selector."
                )

            with page.expect_download(timeout=timeout_ms) as download_info:
                page.locator(str(download_button_selector)).first.click(timeout=timeout_ms)
            download = download_info.value

            suggested_name = download.suggested_filename or config.dest_filename
            temp_download_path = download_dir / f"tmp-{int(time.time() * 1000)}-{suggested_name}"
            download.save_as(str(temp_download_path))

            if not temp_download_path.exists() or temp_download_path.stat().st_size <= 0:
                raise QADFileDownloadError(
                    "QAD download did not produce a non-empty file. Verify selectors/export behavior."
                )

            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                dest.unlink()
            shutil.move(str(temp_download_path), str(dest))

            if not dest.exists() or dest.stat().st_size <= 0:
                raise QADFileDownloadError(
                    "Downloaded file validation failed: destination file missing or empty."
                )

            size = dest.stat().st_size
            sha = sha256_file(str(dest))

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
        except Exception as exc:
            return self._failed_result(config, t0, str(exc))

    @classmethod
    def download_many(
        cls,
        configs: list[DownloadConfig],
        month: str | date | None = None,
        qad_settings: dict[str, str] | None = None,
    ) -> list[DownloadResult]:
        if not configs:
            return []

        if qad_settings is None:
            from src.downloaders.qad.settings import load_qad_settings

            qad_settings = load_qad_settings()

        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            error = (
                "Playwright is not installed. Install dependencies with:\n"
                "  pip install playwright\n"
                "  python -m playwright install chromium"
            )
            return [
                cls._failed_result(cfg, time.time(), error)
                for cfg in configs
            ]

        reference = configs[0]
        runner = cls(reference)

        LOGGER.info("Starting QAD batch download for %s files.", len(configs))
        LOGGER.info("Launching one QAD browser session.")

        context = None
        page = None
        lock_path: Path | None = None
        results: list[DownloadResult] = []

        try:
            with sync_playwright() as playwright:
                context, page, lock_path = runner._open_context(reference, qad_settings, playwright)

                try:
                    runner.do_login(page, reference, qad_settings)
                    LOGGER.info("QAD login confirmed.")
                except Exception as exc:
                    error_text = f"Shared QAD login failed: {exc}"
                    LOGGER.error(error_text)
                    return [
                        cls._failed_result(cfg, time.time(), error_text)
                        for cfg in configs
                    ]

                for index, cfg in enumerate(configs):
                    if page is None or context is None:
                        session_error = "QAD browser session is unavailable."
                        results.append(cls._failed_result(cfg, time.time(), session_error))
                        continue

                    try:
                        if hasattr(page, "is_closed") and page.is_closed():
                            raise QADSessionError("QAD browser page closed unexpectedly.")
                        if hasattr(context, "pages") and not context.pages:
                            raise QADSessionError("QAD browser context has no active pages.")

                        LOGGER.info("Downloading QAD file: %s", cfg.file_key)
                        result = runner._download_one_file(page, cfg, qad_settings)
                        if result.status == "downloaded":
                            LOGGER.info("Download complete: %s", cfg.file_key)
                        else:
                            LOGGER.error("Download failed: %s", cfg.file_key)
                        results.append(result)
                    except QADSessionError as exc:
                        session_error = f"QAD browser session error: {exc}"
                        LOGGER.error(session_error)
                        results.append(cls._failed_result(cfg, time.time(), session_error))
                        for remaining in configs[index + 1 :]:
                            results.append(
                                cls._failed_result(
                                    remaining,
                                    time.time(),
                                    "QAD browser session became unusable; remaining files were not attempted.",
                                )
                            )
                        break

        finally:
            LOGGER.info("Closing QAD browser session.")
            if context is not None:
                try:
                    context.close()
                except Exception:
                    pass
            if lock_path and lock_path.exists():
                try:
                    lock_path.unlink()
                except Exception:
                    pass

        return results

    def download(self) -> DownloadResult:
        results = self.download_many([self.config])
        return results[0]
