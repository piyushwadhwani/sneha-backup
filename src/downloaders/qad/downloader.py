from __future__ import annotations

import asyncio
import sys
from contextlib import contextmanager
from collections import OrderedDict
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

# Attach the StreamHandler to the PACKAGE logger ("src.downloaders.qad") so
# every qad.* sub-module logger propagates to it — including the sibling
# QADReportDownloader in report_downloader.py.  Previously this was attached
# only to this module's logger, so report_downloader's LOGGER had nothing to
# write to on the console (its FileHandler is attached separately on demand).
_PKG_LOGGER = logging.getLogger("src.downloaders.qad")
_PKG_LOGGER.setLevel(logging.DEBUG)
if not any(isinstance(h, logging.StreamHandler) for h in _PKG_LOGGER.handlers):
    _h = logging.StreamHandler()
    _h.setLevel(logging.DEBUG)
    _h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    _PKG_LOGGER.addHandler(_h)


_step_last_time: float = 0.0


@contextmanager
def _proactor_loop_policy():
    """Ensure new asyncio loops use ProactorEventLoop on Windows.

    Why: Streamlit/tornado set WindowsSelectorEventLoopPolicy globally, but
    Playwright's sync_api spawns a dispatcher thread that calls
    asyncio.new_event_loop() — that loop inherits the current policy. A
    SelectorEventLoop on Windows cannot do subprocess_exec, so launching
    Chromium raises NotImplementedError. Swap to Proactor for the duration
    of the Playwright call, then restore so the host loop is untouched.
    """
    if sys.platform != "win32":
        yield
        return
    prev = asyncio.get_event_loop_policy()
    if not isinstance(prev, asyncio.WindowsProactorEventLoopPolicy):
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    try:
        yield
    finally:
        asyncio.set_event_loop_policy(prev)


def _prompt_credentials_gui(
    password_env: str,
    token_env: str = "QAD_AUTHENTICATOR_TOKEN",
) -> tuple[str | None, str]:
    """
    Show a Tkinter dialog for QAD credentials.

    Returns (password_override_or_None, totp_token).
    password_override is None when the user left the field blank and the env var is already set.
    Raises QADLoginError if the user cancels.

    If ``QAD_AUTHENTICATOR_TOKEN`` is set in the environment, the TOTP entry
    field is pre-filled with that value so the user can review and click OK
    without re-typing.  (Useful for development loops; in production the
    Streamlit UI passes credentials directly and Tkinter is bypassed.)
    """
    import tkinter as tk
    from tkinter import messagebox

    env_password_set = bool(os.environ.get(password_env, "").strip())
    env_token = os.environ.get(token_env, "").strip()
    result: dict[str, object] = {"password": None, "token": None, "cancelled": False}

    root = tk.Tk()
    root.title("QAD Login")
    root.resizable(False, False)
    root.lift()
    root.attributes("-topmost", True)

    pad = {"padx": 10, "pady": 4}

    tk.Label(root, text="Password:", anchor="e").grid(row=0, column=0, sticky="e", **pad)
    password_var = tk.StringVar()
    tk.Entry(root, textvariable=password_var, show="*", width=32).grid(row=0, column=1, sticky="w", **pad)

    if env_password_set:
        pw_hint = f"Leave blank to use {password_env}"
        pw_hint_color = "grey"
    else:
        pw_hint = f"{password_env} not set — password required"
        pw_hint_color = "#c0392b"
    tk.Label(root, text=pw_hint, fg=pw_hint_color, font=("TkDefaultFont", 8)).grid(
        row=1, column=1, sticky="w", padx=10, pady=(0, 6)
    )

    tk.Label(root, text="Authenticator Token:", anchor="e").grid(row=2, column=0, sticky="e", **pad)
    token_var = tk.StringVar(value=env_token)
    token_entry = tk.Entry(root, textvariable=token_var, width=32)
    token_entry.grid(row=2, column=1, sticky="w", **pad)
    if env_token:
        tok_hint = f"Pre-filled from {token_env}"
        tok_hint_color = "grey"
    else:
        tok_hint = "Required"
        tok_hint_color = "#c0392b"
    tk.Label(root, text=tok_hint, fg=tok_hint_color, font=("TkDefaultFont", 8)).grid(
        row=3, column=1, sticky="w", padx=10, pady=(0, 8)
    )

    btn_frame = tk.Frame(root)
    btn_frame.grid(row=4, column=0, columnspan=2, pady=(4, 12))

    ok_btn = tk.Button(btn_frame, text="OK", width=10, state="disabled")
    ok_btn.pack(side="left", padx=8)
    tk.Button(btn_frame, text="Cancel", width=10, command=lambda: _on_cancel()).pack(side="left", padx=8)

    def _on_token_change(*_: object) -> None:
        ok_btn.config(state="normal" if token_var.get().strip() else "disabled")

    token_var.trace_add("write", _on_token_change)
    # If we pre-filled from the env var, enable OK right away.
    _on_token_change()

    def _on_ok() -> None:
        password = password_var.get().strip() or None
        token = token_var.get().strip()
        if not token:
            messagebox.showerror("Required", "Authenticator token is required.", parent=root)
            return
        if not env_password_set and not password:
            messagebox.showerror(
                "Required",
                f"Password is required — {password_env} is not set.",
                parent=root,
            )
            return
        result["password"] = password
        result["token"] = token
        root.destroy()

    def _on_cancel() -> None:
        result["cancelled"] = True
        root.destroy()

    ok_btn.config(command=_on_ok)
    root.protocol("WM_DELETE_WINDOW", _on_cancel)
    root.bind("<Return>", lambda _: _on_ok())
    root.bind("<Escape>", lambda _: _on_cancel())

    root.update_idletasks()
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    w, h = root.winfo_reqwidth(), root.winfo_reqheight()
    root.geometry(f"+{(sw - w) // 2}+{(sh - h) // 2}")

    token_entry.focus_set()
    root.mainloop()

    if result["cancelled"]:
        raise QADLoginError("QAD login cancelled by user.")

    return result["password"], str(result["token"])


def _step(msg: str) -> None:
    global _step_last_time
    now = time.time()
    elapsed = f" (+{now - _step_last_time:.1f}s)" if _step_last_time else ""
    _step_last_time = now
    print(f"[QAD {time.strftime('%H:%M:%S')}]{elapsed} {msg}", flush=True)


class QADDownloader(BaseDownloader):
    source_type = "qad_playwright"
    QAD_SAML_BUTTON_SELECTOR = "button#logInBtnHSIO_Prod_SAML"
    MICROSOFT_USERNAME_SELECTOR = "input#i0116, input[name='loginfmt']"
    MICROSOFT_PASSWORD_SELECTOR = "input#i0118, input[name='passwd']"
    MICROSOFT_SUBMIT_SELECTOR = "input#idSIButton9"
    QAD_LOGGED_IN_SELECTOR = (
        "#kMenuWebShell"
    )

    def __init__(self, config: DownloadConfig):
        super().__init__(config)
        self._logged_in = False
        self._session_defaults: dict[str, str | int | bool | Path | None] = {}
        self._login_config: DownloadConfig = config
        self._qad_settings: dict[str, str] = {}
        self._app_token: str | None = None
        self._password_override: str | None = None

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

    @classmethod
    def _failed_result(
        cls,
        config: DownloadConfig,
        t0: float,
        error: str,
        note: str | None = None,
    ) -> DownloadResult:
        return DownloadResult(
            file_key=config.file_key,
            dest_filename=config.dest_filename,
            status="failed",
            source_type=cls.source_type,
            dest_path=str(cls._dest_path_for(config)),
            size_bytes=None,
            sha256=None,
            duration_seconds=round(time.time() - t0, 3),
            error=error,
            note=note,
        )

    @staticmethod
    def _resolve_max_attempts(qad_settings: dict[str, str] | None) -> int:
        """Return per-file max download attempts (default 3, min 1)."""
        raw = ((qad_settings or {}).get("download_max_attempts", "") or "").strip()
        if not raw:
            return 3
        try:
            value = int(float(raw))
        except ValueError:
            return 3
        return max(1, value)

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

    def _is_visible(self, page, selector: str, timeout_ms: int = 1000) -> bool:
        try:
            page.locator(selector).first.wait_for(state="visible", timeout=timeout_ms)
            return True
        except Exception:
            return False

    def _click_if_visible(self, page, selector: str, timeout_ms: int = 1000) -> bool:
        if not self._is_visible(page, selector, timeout_ms=timeout_ms):
            return False
        page.locator(selector).first.click(timeout=timeout_ms)
        return True

    def _is_logged_in(self, page) -> bool:
        if self._is_visible(page, self.QAD_LOGGED_IN_SELECTOR, timeout_ms=1000):
            return True

        if self._is_visible(page, self.QAD_SAML_BUTTON_SELECTOR, timeout_ms=1000):
            self._logged_in = False
            return False

        if not self._logged_in:
            return False

        try:
            current_url = (page.url or "").lower()
        except Exception:
            self._logged_in = False
            return False

        if "microsoft" in current_url:
            self._logged_in = False
            return False

        return True

    def _wait_for_logged_in(self, page, timeout_ms: int) -> bool:
        return self._is_visible(page, self.QAD_LOGGED_IN_SELECTOR, timeout_ms=timeout_ms)

    def _get_username(self) -> str:
        from src.downloaders.qad.settings import resolve_username_env

        env_var = resolve_username_env(
            source_options=dict(self._login_config.options or {}),
            qad_settings=self._qad_settings,
        )
        username = os.environ.get(env_var, "").strip()
        if not username:
            raise QADLoginError(f"Environment variable '{env_var}' is not set or is empty.")
        return username

    def _get_password(self) -> str:
        if self._password_override:
            return self._password_override

        from src.downloaders.qad.settings import resolve_password_env

        env_var = resolve_password_env(
            config_password_env=self._login_config.password_env,
            qad_settings=self._qad_settings,
        )
        password = os.environ.get(env_var, "")
        if not password:
            raise QADLoginError(f"Environment variable '{env_var}' is not set or is empty.")
        return password

    def _get_login_timeout_ms(self) -> int:
        return int(self._session_defaults.get("login_timeout_ms") or 180000)

    def _is_headless(self) -> bool:
        return bool(self._session_defaults.get("headless"))

    def do_login(self, page) -> bool:
        """Idempotent QAD login helper for shared-session mode."""
        timeout_ms = self._get_login_timeout_ms()
        login_url = self._session_defaults.get("login_url")
        if not login_url:
            raise QADLoginError("QAD login URL is not configured for this session.")

        if self._is_logged_in(page):
            self._logged_in = True
            _step("Already logged in — skipping login.")
            LOGGER.info("QAD login already active.")
            return True

        _step(f"Navigating to QAD login URL: {login_url}")
        try:
            page.goto(str(login_url), wait_until="domcontentloaded", timeout=timeout_ms)
        except Exception as exc:
            raise QADLoginError(f"Could not open QAD login URL: {exc}") from exc
        _step("Login page loaded.")

        if self._is_logged_in(page):
            self._logged_in = True
            _step("QAD login confirmed (session still active).")
            LOGGER.info("QAD login confirmed.")
            return True

        _step("Checking for SAML sign-in button...")
        if self._click_if_visible(page, self.QAD_SAML_BUTTON_SELECTOR, timeout_ms=2000):
            _step("SAML button found — clicked. Waiting for Microsoft login page...")
            LOGGER.info("Clicking QAD SAML sign-in button.")
            page.wait_for_timeout(500)

        _step("Checking for Microsoft username field...")
        if self._is_visible(
            page,
            self.MICROSOFT_USERNAME_SELECTOR,
            timeout_ms=3000,
        ):
            _step("Username field detected — entering username and submitting.")
            LOGGER.info("Microsoft username step detected.")
            page.locator(self.MICROSOFT_USERNAME_SELECTOR).first.fill(self._get_username())
            if not self._click_if_visible(page, self.MICROSOFT_SUBMIT_SELECTOR, timeout_ms=2000):
                raise QADLoginError("Microsoft username step did not expose the submit button.")
            page.wait_for_timeout(500)

        if self._is_logged_in(page):
            self._logged_in = True
            _step("QAD login confirmed after username step.")
            LOGGER.info("QAD login confirmed.")
            return True

        _step("Checking for Microsoft password field...")
        if self._is_visible(
            page,
            self.MICROSOFT_PASSWORD_SELECTOR,
            timeout_ms=3000,
        ):
            _step("Password field detected — entering password and submitting.")
            LOGGER.info("Microsoft password step detected.")
            page.locator(self.MICROSOFT_PASSWORD_SELECTOR).first.fill(self._get_password())
            if not self._click_if_visible(page, self.MICROSOFT_SUBMIT_SELECTOR, timeout_ms=2000):
                raise QADLoginError("Microsoft password step did not expose the submit button.")
            page.wait_for_timeout(1000)

            if self._app_token:
                _step("App token provided — clicking 'Sign in another way'...")
                if not self._click_if_visible(page, "#signInAnotherWay", timeout_ms=5000):
                    raise QADLoginError(
                        "Could not find 'Sign in another way' link. "
                        "MFA prompt may not have appeared."
                    )
                page.wait_for_timeout(1000)

                _step("Clicking 'Use a verification code'...")
                try:
                    page.locator(
                        "div[data-bind='text: display']",
                        has_text="Use a verification code",
                    ).first.click(timeout=5000)
                except Exception as exc:
                    raise QADLoginError(
                        f"Could not click 'Use a verification code': {exc}"
                    ) from exc
                page.wait_for_timeout(1000)

                _step("Entering verification code...")
                OTC_SELECTOR = "input#idTxtBx_SAOTCC_OTC"
                if not self._is_visible(page, OTC_SELECTOR, timeout_ms=5000):
                    raise QADLoginError("Verification code input field not visible.")
                page.locator(OTC_SELECTOR).first.fill(self._app_token)
                page.wait_for_timeout(500)

                if not self._click_if_visible(page, "#idSubmit_SAOTCC_Continue", timeout_ms=3000):
                    raise QADLoginError("Could not find 'Continue' button after verification code entry.")
                page.wait_for_timeout(1000)
                _step("Verification code submitted.")

        if self._is_logged_in(page):
            self._logged_in = True
            _step("QAD login confirmed after password step.")
            LOGGER.info("QAD login confirmed.")
            return True

        current_url = ""
        try:
            current_url = page.url or ""
        except Exception:
            current_url = ""

        _step(f"Checking for extra Microsoft submit step... (current URL: {current_url[:80]})")
        if (
            "microsoft" in current_url.lower()
            and not self._is_visible(page, self.MICROSOFT_USERNAME_SELECTOR, timeout_ms=1000)
            and not self._is_visible(page, self.MICROSOFT_PASSWORD_SELECTOR, timeout_ms=1000)
            and self._click_if_visible(page, self.MICROSOFT_SUBMIT_SELECTOR, timeout_ms=2000)
        ):
            _step("Extra submit button clicked (e.g. 'Stay signed in').")
            page.wait_for_timeout(500)

        if self._is_logged_in(page):
            self._logged_in = True
            _step("QAD login confirmed after extra submit step.")
            LOGGER.info("QAD login confirmed.")
            return True

        if self._is_headless():
            raise QADLoginError(
                "QAD login requires MFA/manual interaction but browser is running headless."
            )

        _step("MFA or manual step required — waiting for you to complete login in the browser.")
        LOGGER.info("Waiting for manual MFA/login completion.")
        print("Complete MFA/login in the browser. Waiting for QAD user menu...")
        LOGGER.info("Waiting for QAD login confirmation.")
        if not self._wait_for_logged_in(page, timeout_ms=timeout_ms):
            raise QADLoginError("QAD login did not reach the authenticated user menu.")

        self._logged_in = True
        _step("QAD login confirmed.")
        LOGGER.info("QAD login confirmed.")
        return True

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

        self._login_config = reference_config
        self._qad_settings = dict(qad_settings)
        self._logged_in = False

        self._session_defaults = {
            "login_url": login_url,
            "export_url": get_qad_setting("export_url", source_options, qad_settings),
            "headless": headless,
            "profile_dir": profile_dir,
            "download_dir": download_dir,
            "login_timeout_ms": login_timeout_ms,
            "download_timeout_ms": download_timeout_ms,
        }

        profile_dir.mkdir(parents=True, exist_ok=True)
        download_dir.mkdir(parents=True, exist_ok=True)

        # Clean up stale locks left by previous crashes or manual termination
        # (Ctrl+C, kill, OS shutdown). Two sources:
        #   1. Our own .lock next to the profile — created with O_EXCL below.
        #   2. Chrome's SingletonLock/Cookie/Socket inside the profile, left
        #      when the Chrome process itself died ungracefully.
        # We assume a single concurrent instance (documented).
        lock_path = profile_dir.parent / ".lock"
        if lock_path.exists():
            LOGGER.warning("Removing stale QAD profile lock at %s.", lock_path)
            try:
                lock_path.unlink()
            except OSError as exc:
                raise QADSessionError(
                    f"Could not remove stale lock at {lock_path}: {exc}. "
                    "Delete the file manually and retry."
                ) from exc
        for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
            stale = profile_dir / name
            try:
                stale.unlink(missing_ok=True)
            except OSError:
                pass  # best-effort; Chrome will recreate as needed

        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
        except FileExistsError as exc:
            raise QADSessionError(
                "QAD Chrome profile appears to be in use by another instance."
            ) from exc

        _step(f"Launching {browser_channel} browser (headless={headless}, profile={profile_dir})...")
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

        _step("Browser context opened.")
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
            _step(f"Starting download for: {config.file_key}")
            LOGGER.info("[%s] Starting download attempt.", config.file_key)
            LOGGER.info("[%s] Checking login state before download.", config.file_key)
            if not self._is_logged_in(page):
                LOGGER.info("[%s] Not logged in; triggering login.", config.file_key)
                self.do_login(page)
            else:
                LOGGER.info("[%s] Login already active.", config.file_key)

            LOGGER.info("[%s] Resolving URLs and selectors from config.", config.file_key)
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
            _step(
                f"Resolved — url: {target_url or '(none)'} | "
                f"export_btn: {export_button_selector or '(none)'} | "
                f"download_btn: {download_button_selector or '(none)'} | "
                f"timeout: {timeout_ms // 1000}s"
            )
            LOGGER.debug(
                "[%s] file_url=%r export_url=%r export_btn=%r download_btn=%r timeout_ms=%d download_dir=%s",
                config.file_key, file_url, export_url, export_button_selector,
                download_button_selector, timeout_ms, download_dir,
            )

            if target_url:
                _step(f"Navigating to export URL: {target_url}")
                LOGGER.info(
                    "[%s] Navigating to export URL: %s",
                    config.file_key,
                    target_url,
                )
                page.goto(str(target_url), wait_until="domcontentloaded", timeout=timeout_ms)
                _step("Export page loaded.")
                LOGGER.info("[%s] Export page loaded.", config.file_key)
            else:
                _step("No target URL — skipping navigation.")
                LOGGER.info("[%s] No target URL configured; skipping navigation.", config.file_key)

            if export_button_selector:
                _step(f"Clicking export button: {export_button_selector}")
                LOGGER.info("[%s] Clicking export button.", config.file_key)
                page.locator(str(export_button_selector)).first.click(timeout=timeout_ms)
                _step("Export button clicked.")
                LOGGER.info("[%s] Export button click complete.", config.file_key)
            else:
                _step("No export button selector — skipping export click.")
                LOGGER.info("[%s] No export button selector configured; skipping click.", config.file_key)

            if not download_button_selector:
                raise QADFileDownloadError(
                    "Missing download_button_selector for QAD file. "
                    "Set options.download_button_selector or qad_settings.download_button_selector."
                )

            _step(f"Clicking download button and waiting for file: {download_button_selector}")
            LOGGER.info("[%s] Waiting for browser download to start.", config.file_key)
            with page.expect_download(timeout=timeout_ms) as download_info:
                page.locator(str(download_button_selector)).first.click(timeout=timeout_ms)
            download = download_info.value

            suggested_name = download.suggested_filename or config.dest_filename
            _step(f"Download received: {suggested_name}")
            LOGGER.info("[%s] Browser download started: %s", config.file_key, suggested_name)
            temp_download_path = download_dir / f"tmp-{int(time.time() * 1000)}-{suggested_name}"
            LOGGER.info("[%s] Saving download to temp path.", config.file_key)
            download.save_as(str(temp_download_path))
            _step(f"Download saved to temp path: {temp_download_path}")

            if not temp_download_path.exists() or temp_download_path.stat().st_size <= 0:
                raise QADFileDownloadError(
                    "QAD download did not produce a non-empty file. Verify selectors/export behavior."
                )
            LOGGER.info("[%s] Downloaded file saved to temp path successfully.", config.file_key)

            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                LOGGER.info("[%s] Replacing existing destination file.", config.file_key)
                dest.unlink()
            shutil.move(str(temp_download_path), str(dest))
            _step(f"File moved to destination: {dest}")

            if not dest.exists() or dest.stat().st_size <= 0:
                raise QADFileDownloadError(
                    "Downloaded file validation failed: destination file missing or empty."
                )

            size = dest.stat().st_size
            sha = sha256_file(str(dest))
            _step(f"File validated: {size:,} bytes.")
            LOGGER.info("[%s] Download completed successfully (%d bytes).", config.file_key, size)
            LOGGER.debug("[%s] sha256=%s", config.file_key, sha)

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
            LOGGER.exception("[%s] Download failed: %s", config.file_key, exc)
            return self._failed_result(config, t0, str(exc))

    @classmethod
    def download_many(
        cls,
        configs: list[DownloadConfig],
        month: str | date | None = None,
        qad_settings: dict[str, str] | None = None,
        credentials: dict | None = None,
    ) -> list[DownloadResult]:
        """
        Run the QAD batch download.

        Args:
            configs:     One DownloadConfig per file to download.
            month:       Reporting period (str 'YYYY-MM' or date).  Used by
                         QADReportDownloader to inject reporting_yyyymm.
            qad_settings: Pre-loaded qad_settings sheet contents.  Loaded from
                         config/settings.xlsx if omitted.
            credentials: REQUIRED for QAD login.  Keys:
                           'password' — QAD/Microsoft password.  If empty/missing
                                        the env var named by `password_env` is used.
                           'totp'     — One-time MFA verification code.
                         The caller (Streamlit UI or CLI) is responsible for
                         collecting these — this module does not prompt.
        """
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

        from src.downloaders.qad.settings import resolve_password_env
        password_env = resolve_password_env(
            config_password_env=reference.password_env,
            qad_settings=qad_settings,
        )

        # Credentials decision tree:
        #   1. If the caller passed a credentials dict (Streamlit UI, CLI
        #      fast-path), use it verbatim.
        #   2. Else check QAD_PASSWORD and QAD_AUTHENTICATOR_TOKEN env vars.
        #      If BOTH are set, use them directly (unattended runs).
        #   3. Otherwise pop the Tkinter dialog — pre-filled from whichever
        #      env var IS set.
        creds_dict = credentials
        if creds_dict is None:
            pw_env = os.environ.get(password_env, "").strip()
            token_env = os.environ.get("QAD_AUTHENTICATOR_TOKEN", "").strip()
            if pw_env and token_env:
                creds_dict = {"password": pw_env, "totp": token_env}
            else:
                pwd, totp = _prompt_credentials_gui(password_env)
                creds_dict = {"password": pwd or "", "totp": totp}

        if not (creds_dict.get("totp") or "").strip():
            err = (
                "QAD download requires a one-time TOTP code in credentials['totp']. "
                "The caller (UI or CLI) must collect this before calling download_many()."
            )
            return [cls._failed_result(cfg, time.time(), err) for cfg in configs]

        runner._password_override = (creds_dict.get("password") or "").strip() or None
        runner._app_token = (creds_dict.get("totp") or "").strip()

        _step(f"Starting QAD batch download for {len(configs)} file(s).")
        LOGGER.info("Starting QAD batch download for %s files.", len(configs))
        LOGGER.info("Launching one QAD browser session.")

        context = None
        page = None
        lock_path: Path | None = None
        results: list[DownloadResult] = []

        try:
            with _proactor_loop_policy(), sync_playwright() as playwright:
                context, page, lock_path = runner._open_context(reference, qad_settings, playwright)

                try:
                    if not runner.do_login(page):
                        raise QADLoginError("QAD login did not complete successfully.")
                except Exception as exc:
                    error_text = f"Shared QAD login failed: {exc}"
                    LOGGER.error(error_text)
                    return [
                        cls._failed_result(cfg, time.time(), error_text)
                        for cfg in configs
                    ]

                # Group configs by domain for ordering and log readability —
                # all files for one domain run together — but each FILE gets
                # its own fresh tab so that state (open inbox, popups, stuck
                # filters) cannot leak between files.  Retries also get a
                # fresh tab, since retrying on a poisoned tab is pointless.
                groups: "OrderedDict[str, list[tuple[int, DownloadConfig]]]" = OrderedDict()
                for index, cfg in enumerate(configs):
                    domain = ((cfg.options or {}).get("domain") or "").strip()
                    groups.setdefault(domain, []).append((index, cfg))

                max_attempts = cls._resolve_max_attempts(qad_settings)
                _step(
                    f"Grouped {len(configs)} file(s) into {len(groups)} domain "
                    f"group(s); one tab per file; max {max_attempts} attempt(s) per file."
                )

                results_by_index: dict[int, DownloadResult] = {}
                session_died = False
                session_error_text = ""
                total = len(configs)

                from src.downloaders.qad.domains import go_to_domain
                from src.downloaders.qad.timeouts import QADTimeouts

                def _open_fresh_tab() -> "tuple[object, str]":
                    """
                    Open a new tab in the existing context, navigate it onto a
                    QAD URL so the shared session can rehydrate, then verify
                    login.  Returns (tab, '') on success, (None, error_text)
                    on failure.  Only a true context/login failure here counts
                    as session death.

                    NOTE: a fresh tab starts on about:blank.  We must navigate
                    it explicitly — runner.do_login() short-circuits when
                    runner._logged_in is already True, so without this goto()
                    the tab would stay on about:blank and the downstream
                    go_to_domain() call would fail against an empty page.
                    """
                    try:
                        new_tab = context.new_page()
                    except Exception as exc:
                        return None, f"Could not open a new browser tab: {exc}"

                    login_url = runner._session_defaults.get("login_url")
                    login_timeout_ms = runner._get_login_timeout_ms()
                    try:
                        new_tab.goto(
                            str(login_url),
                            wait_until="domcontentloaded",
                            timeout=login_timeout_ms,
                        )
                    except Exception as exc:
                        try:
                            new_tab.close()
                        except Exception:
                            pass
                        return None, f"Could not navigate new tab to QAD: {exc}"

                    try:
                        runner.do_login(new_tab)
                    except Exception as exc:
                        try:
                            new_tab.close()
                        except Exception:
                            pass
                        return None, f"Login on new tab failed: {exc}"
                    return new_tab, ""

                for domain, items in groups.items():
                    if session_died:
                        for idx, rem_cfg in items:
                            if idx not in results_by_index:
                                results_by_index[idx] = cls._failed_result(
                                    rem_cfg, time.time(), session_error_text,
                                )
                        continue

                    _step(
                        f"--- Domain group: {domain or '(default)'} "
                        f"({len(items)} file(s)) ---"
                    )

                    for idx, cfg in items:
                        if session_died:
                            results_by_index[idx] = cls._failed_result(
                                cfg, time.time(), session_error_text,
                            )
                            continue

                        last_result: DownloadResult | None = None
                        for attempt in range(1, max_attempts + 1):
                            is_final = attempt == max_attempts
                            opts = dict(cfg.options or {})
                            opts["_skip_domain_switch"] = True
                            opts["_attempt"] = attempt
                            opts["_is_final_attempt"] = is_final
                            cfg.options = opts

                            _step(
                                f"File {idx + 1}/{total}: {cfg.file_key} "
                                f"(attempt {attempt}/{max_attempts})"
                            )
                            LOGGER.info(
                                "Downloading QAD file: %s (attempt %d/%d) on fresh tab.",
                                cfg.file_key, attempt, max_attempts,
                            )

                            # 1. Fresh tab per attempt.
                            tab, open_err = _open_fresh_tab()
                            if tab is None:
                                # Could not open or log in a new tab → context is dead.
                                session_died = True
                                session_error_text = open_err
                                LOGGER.error(open_err)
                                last_result = cls._failed_result(cfg, time.time(), open_err)
                                break

                            # 2. Switch domain on this fresh tab.
                            if domain:
                                try:
                                    tmts = QADTimeouts()
                                    go_to_domain(tab, domain, tmts)
                                except Exception as exc:
                                    err = f"Domain switch failed for '{domain}': {exc}"
                                    LOGGER.warning(err)
                                    last_result = cls._failed_result(cfg, time.time(), err)
                                    try:
                                        tab.close()
                                    except Exception:
                                        pass
                                    if not is_final:
                                        _step(
                                            f"  -> attempt {attempt}/{max_attempts} FAILED "
                                            f"(domain switch): {exc}"
                                        )
                                        time.sleep(5)
                                    continue

                            # 3. Run the download on this fresh tab.
                            try:
                                last_result = runner._download_one_file(tab, cfg, qad_settings)
                            except QADSessionError as exc:
                                # Per-tab failure — verify the context is still alive.
                                err = f"Tab-level session error: {exc}"
                                LOGGER.warning(err)
                                last_result = cls._failed_result(cfg, time.time(), err)
                            except Exception as exc:
                                err = f"Unexpected error during download: {exc}"
                                LOGGER.warning(err)
                                last_result = cls._failed_result(cfg, time.time(), err)
                            finally:
                                try:
                                    tab.close()
                                except Exception:
                                    pass

                            if last_result.status == "downloaded":
                                _step(
                                    f"  -> downloaded ({last_result.size_bytes:,} bytes, "
                                    f"{last_result.duration_seconds}s)"
                                )
                                LOGGER.info("Download complete: %s", cfg.file_key)
                                break

                            _step(
                                f"  -> attempt {attempt}/{max_attempts} FAILED: "
                                f"{last_result.error}"
                            )
                            LOGGER.warning(
                                "Download attempt %d/%d failed for %s: %s",
                                attempt, max_attempts, cfg.file_key, last_result.error,
                            )

                            if not is_final:
                                time.sleep(5)

                        if last_result is not None:
                            results_by_index[idx] = last_result

                # Assemble results in original input order.
                for i, cfg in enumerate(configs):
                    if i in results_by_index:
                        results.append(results_by_index[i])
                    else:
                        results.append(
                            cls._failed_result(
                                cfg,
                                time.time(),
                                "QAD download skipped: file was not attempted.",
                            )
                        )

        finally:
            _step("Closing QAD browser session.")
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

        ok = sum(1 for r in results if r.status == "downloaded")
        _step(f"Batch complete: {ok}/{len(results)} file(s) downloaded successfully.")
        return results

    def download(self) -> DownloadResult:
        results = self.download_many([self.config])
        return results[0]
