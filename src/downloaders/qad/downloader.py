from __future__ import annotations

import logging
import os
import shutil
import time
from pathlib import Path

from src.download_contracts import BaseDownloader, DownloadResult
from src.utils import sha256_file

LOGGER = logging.getLogger(__name__)


class QADDownloader(BaseDownloader):
    source_type = "qad_playwright"

    def _option(self, name: str, default: str | None = None) -> str | None:
        """Read a setting from the source-row options dict."""
        value = (self.config.options or {}).get(name)
        if value is None:
            return default
        text = str(value).strip()
        return text if text else default

    def _get_qad_timeout_ms(self, qad_settings: dict[str, str]) -> int:
        """Resolve download timeout (ms) with source-row > qad_settings > config > 120s."""
        timeout_text = self._option("download_timeout_seconds")
        if timeout_text is None:
            timeout_text = qad_settings.get("download_timeout_seconds", "")
        if timeout_text:
            try:
                timeout_seconds = int(float(timeout_text))
            except ValueError as exc:
                raise ValueError(
                    "QAD option 'download_timeout_seconds' must be a numeric value."
                ) from exc
        else:
            timeout_seconds = self.config.timeout_seconds
        if timeout_seconds <= 0:
            timeout_seconds = 120
        return int(timeout_seconds * 1000)

    def _qad_get_password(self, qad_settings: dict[str, str]) -> str:
        """Read QAD password from the configured env var with global fallback."""
        from src.downloaders.qad.settings import resolve_password_env
        env_var = resolve_password_env(
            config_password_env=self.config.password_env,
            qad_settings=qad_settings,
        )
        if not env_var:
            raise ValueError(
                f"No password_env configured for '{self.config.file_key}'. "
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

    def download(self) -> DownloadResult:
        t0 = time.time()
        self._ensure_dest_dir()
        dest = Path(self._dest_path())
        context = None
        lock_path: Path | None = None

        try:
            try:
                from playwright.sync_api import sync_playwright
            except ImportError:
                return DownloadResult(
                    file_key=self.config.file_key,
                    dest_filename=self.config.dest_filename,
                    status="failed",
                    source_type=self.source_type,
                    dest_path=str(dest),
                    size_bytes=None,
                    sha256=None,
                    duration_seconds=round(time.time() - t0, 3),
                    error=(
                        "Playwright is not installed. Install dependencies with:\n"
                        "  pip install playwright\n"
                        "  python -m playwright install chromium"
                    ),
                )

            from src.downloaders.qad.settings import (
                load_qad_settings,
                get_qad_setting,
                resolve_profile_dir,
                resolve_download_dir,
                resolve_qad_url,
                resolve_headless,
                resolve_username_env,
            )

            qad_settings = load_qad_settings()
            source_options = dict(self.config.options or {})

            login_url = resolve_qad_url(
                source_host=self.config.host,
                source_options=source_options,
                qad_settings=qad_settings,
            )
            if not login_url:
                raise ValueError(
                    "QAD login URL is missing. Set host, options.login_url, "
                    "or qad_settings.qad_url in settings.xlsx."
                )

            export_url = get_qad_setting("export_url", source_options, qad_settings)
            username_selector = get_qad_setting("username_selector", source_options, qad_settings)
            password_selector = get_qad_setting("password_selector", source_options, qad_settings)
            submit_selector = get_qad_setting("submit_selector", source_options, qad_settings)
            export_button_selector = get_qad_setting("export_button_selector", source_options, qad_settings)
            download_button_selector = get_qad_setting("download_button_selector", source_options, qad_settings)
            post_login_url_contains = get_qad_setting("post_login_url_contains", source_options, qad_settings)
            timeout_ms = self._get_qad_timeout_ms(qad_settings)
            headless = resolve_headless(source_options, qad_settings)

            profile_dir = resolve_profile_dir(source_options, qad_settings)
            download_dir = resolve_download_dir(source_options, qad_settings)
            profile_dir.mkdir(parents=True, exist_ok=True)
            download_dir.mkdir(parents=True, exist_ok=True)

            lock_path = profile_dir.parent / ".lock"
            try:
                fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
            except FileExistsError:
                raise RuntimeError(
                    "QAD Chrome profile appears to be in use. Close other automation/browser "
                    "sessions or remove the stale lock file."
                )

            LOGGER.info("Starting QAD Playwright download for '%s'.", self.config.file_key)
            LOGGER.info("Using configured Chrome profile directory.")

            with sync_playwright() as playwright:
                try:
                    context = playwright.chromium.launch_persistent_context(
                        user_data_dir=str(profile_dir),
                        headless=headless,
                        accept_downloads=True,
                        downloads_path=str(download_dir),
                    )
                except Exception as exc:
                    raise RuntimeError(
                        "Failed to launch Chromium for QAD automation. "
                        "Playwright is installed but browsers may not be. Run:\n"
                        "  python -m playwright install chromium"
                    ) from exc

                page = context.pages[0] if context.pages else context.new_page()

                LOGGER.info("Opening QAD page.")
                page.goto(login_url, wait_until="domcontentloaded", timeout=timeout_ms)
                initial_url = page.url or login_url

                if username_selector or password_selector:
                    if not (username_selector and password_selector):
                        raise ValueError(
                            "Both options.username_selector and options.password_selector are required "
                            "for automated login."
                        )

                    if (
                        page.locator(username_selector).count() == 0
                        or page.locator(password_selector).count() == 0
                    ):
                        if headless:
                            raise RuntimeError(
                                "Configured QAD login selectors were not found in headless mode. "
                                "Verify options.username_selector and options.password_selector."
                            )
                        self._wait_for_manual_login(
                            page,
                            timeout_ms=timeout_ms,
                            post_login_url_contains=post_login_url_contains,
                            export_url=export_url,
                            initial_url=initial_url,
                        )
                    else:
                        username_env_name = resolve_username_env(source_options, qad_settings)
                        username = os.environ.get(username_env_name, "").strip() or (
                            self.config.username or ""
                        ).strip() or None
                        if not username:
                            raise ValueError(
                                "QAD username is missing. Set username, options.username_env, "
                                "or qad_settings.username_env in settings.xlsx."
                            )
                        password = self._qad_get_password(qad_settings)
                        page.locator(username_selector).first.fill(username)
                        page.locator(password_selector).first.fill(password)
                        if submit_selector:
                            page.locator(submit_selector).first.click()
                        else:
                            page.locator(password_selector).first.press("Enter")

                        self._wait_for_manual_login(
                            page,
                            timeout_ms=timeout_ms,
                            post_login_url_contains=post_login_url_contains,
                            export_url=export_url,
                            initial_url=initial_url,
                        )
                else:
                    if headless:
                        raise RuntimeError(
                            "Headless QAD login requires selectors in options.username_selector and "
                            "options.password_selector."
                        )
                    self._wait_for_manual_login(
                        page,
                        timeout_ms=timeout_ms,
                        post_login_url_contains=post_login_url_contains,
                        export_url=export_url,
                        initial_url=initial_url,
                    )

                if export_url:
                    page.goto(export_url, wait_until="domcontentloaded", timeout=timeout_ms)

                if export_button_selector:
                    page.locator(export_button_selector).first.click(timeout=timeout_ms)

                if not download_button_selector:
                    raise ValueError(
                        "Missing QAD download selector. Set options.download_button_selector "
                        "in Download Sources (and optionally options.export_button_selector)."
                    )

                LOGGER.info("Waiting for download.")
                with page.expect_download(timeout=timeout_ms) as download_info:
                    page.locator(download_button_selector).first.click(timeout=timeout_ms)
                download = download_info.value

                suggested_name = download.suggested_filename or self.config.dest_filename
                temp_download_path = download_dir / f"tmp-{int(time.time() * 1000)}-{suggested_name}"
                download.save_as(str(temp_download_path))

            if not temp_download_path.exists() or temp_download_path.stat().st_size <= 0:
                raise RuntimeError(
                    "QAD download did not produce a non-empty file. "
                    "Verify selectors and export behavior for your environment."
                )

            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                dest.unlink()
            shutil.move(str(temp_download_path), str(dest))

            if not dest.exists() or dest.stat().st_size <= 0:
                raise RuntimeError(
                    "Downloaded file validation failed: destination file does not exist or is empty."
                )

            size = dest.stat().st_size
            sha = sha256_file(str(dest))
            LOGGER.info("Download saved to destination. File size and hash calculated.")

            return DownloadResult(
                file_key=self.config.file_key,
                dest_filename=self.config.dest_filename,
                status="downloaded",
                source_type=self.source_type,
                dest_path=str(dest),
                size_bytes=size,
                sha256=sha,
                duration_seconds=round(time.time() - t0, 3),
            )
        except TimeoutError as exc:
            return DownloadResult(
                file_key=self.config.file_key,
                dest_filename=self.config.dest_filename,
                status="failed",
                source_type=self.source_type,
                dest_path=str(dest),
                size_bytes=None,
                sha256=None,
                duration_seconds=round(time.time() - t0, 3),
                error=(
                    f"QAD download timed out: {exc}. "
                    "Increase options.download_timeout_seconds if needed."
                ),
            )
        except Exception as e:
            return DownloadResult(
                file_key=self.config.file_key,
                dest_filename=self.config.dest_filename,
                status="failed",
                source_type=self.source_type,
                dest_path=str(dest),
                size_bytes=None,
                sha256=None,
                duration_seconds=round(time.time() - t0, 3),
                error=str(e),
            )
        finally:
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
