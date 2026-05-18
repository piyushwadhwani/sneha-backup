"""
Shared QAD settings resolution.

Used by:
  src/downloaders/qad/downloader.py
  scripts/qad_chrome_profile.py

Precedence (highest to lowest):
  CLI / source-row value
  environment variable
  settings.xlsx  qad_settings sheet
  safe default
"""
from __future__ import annotations

import os
from pathlib import Path


# ---------------------------------------------------------------------------
# Default sheet / env names
# ---------------------------------------------------------------------------
_DEFAULT_PROFILE_DIR = "runtime/browser-profiles/qad/chrome-profile"
_DEFAULT_DOWNLOAD_DIR = "runtime/browser-profiles/qad/downloads"
_DEFAULT_BROWSER_CHANNEL = "chromium"


# ---------------------------------------------------------------------------
# Sheet loader
# ---------------------------------------------------------------------------

def load_qad_settings(settings_path: str | Path = "config/settings.xlsx") -> dict[str, str]:
    """
    Load global QAD configuration from the qad_settings sheet.

    Returns an empty dict if the sheet does not exist or the file is missing.
    Never raises — callers rely on graceful fallback.
    """
    path = Path(settings_path)
    if not path.exists():
        return {}
    try:
        from openpyxl import load_workbook
        wb = load_workbook(path, data_only=True)
        if "qad_settings" not in wb.sheetnames:
            return {}
        ws = wb["qad_settings"]
        result: dict[str, str] = {}
        for row in range(2, ws.max_row + 1):
            key_raw = ws.cell(row=row, column=1).value
            val_raw = ws.cell(row=row, column=2).value
            key = str(key_raw).strip() if key_raw is not None else ""
            if not key:
                continue
            value = str(val_raw).strip() if val_raw is not None else ""
            result[key] = value
        return result
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# Individual setting resolver
# ---------------------------------------------------------------------------

def get_qad_setting(
    key: str,
    source_options: dict[str, str] | None = None,
    qad_settings: dict[str, str] | None = None,
    default: str | None = None,
) -> str | None:
    """
    Return the first non-empty value for *key* following this order:
      1. source_options[key]
      2. qad_settings[key]
      3. default
    """
    if source_options:
        val = source_options.get(key, "").strip()
        if val:
            return val
    if qad_settings:
        val = qad_settings.get(key, "").strip()
        if val:
            return val
    return default


# ---------------------------------------------------------------------------
# Bool parsing
# ---------------------------------------------------------------------------

def parse_bool(value: str | None, default: bool = False) -> bool:
    """Parse a truthy/falsy string into a bool."""
    if not value:
        return default
    norm = str(value).strip().lower()
    if norm in {"true", "1", "yes", "y"}:
        return True
    if norm in {"false", "0", "no", "n"}:
        return False
    return default


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------

def _runtime_root() -> Path:
    if Path(".runtime").exists():
        return Path(".runtime")
    if Path("runtime").exists():
        return Path("runtime")
    return Path(".runtime")


def resolve_profile_dir(
    source_options: dict[str, str] | None = None,
    qad_settings: dict[str, str] | None = None,
) -> Path:
    """
    Resolve the Chrome profile directory.

    Precedence:
      source_options.profile_dir (explicit path)
      env[source_options.profile_dir_env]
      env[QAD_CHROME_PROFILE_DIR]
      qad_settings.profile_dir
      default runtime path
    """
    if source_options:
        explicit = source_options.get("profile_dir", "").strip()
        if explicit:
            return Path(explicit)
        env_name = source_options.get("profile_dir_env", "").strip()
        if env_name:
            val = os.environ.get(env_name, "").strip()
            if val:
                return Path(val)

    global_env = os.environ.get("QAD_CHROME_PROFILE_DIR", "").strip()
    if global_env:
        return Path(global_env)

    if qad_settings:
        global_dir = qad_settings.get("profile_dir", "").strip()
        if global_dir:
            return Path(global_dir)

    return _runtime_root() / "browser-profiles" / "qad" / "chrome-profile"


def resolve_download_dir(
    source_options: dict[str, str] | None = None,
    qad_settings: dict[str, str] | None = None,
) -> Path:
    """
    Resolve the browser download staging directory.

    Precedence:
      source_options.download_dir (explicit path)
      env[source_options.download_dir_env]
      env[QAD_DOWNLOAD_DIR]
      qad_settings.download_dir
      default runtime path
    """
    if source_options:
        explicit = source_options.get("download_dir", "").strip()
        if explicit:
            return Path(explicit)
        env_name = source_options.get("download_dir_env", "").strip()
        if env_name:
            val = os.environ.get(env_name, "").strip()
            if val:
                return Path(val)

    global_env = os.environ.get("QAD_DOWNLOAD_DIR", "").strip()
    if global_env:
        return Path(global_env)

    if qad_settings:
        global_dir = qad_settings.get("download_dir", "").strip()
        if global_dir:
            return Path(global_dir)

    return _runtime_root() / "browser-profiles" / "qad" / "downloads"


def resolve_qad_url(
    source_host: str = "",
    source_options: dict[str, str] | None = None,
    qad_settings: dict[str, str] | None = None,
    cli_url: str | None = None,
) -> str | None:
    """
    Resolve the QAD login/export URL.

    Precedence:
      cli_url
      source_options.login_url
      source_host (config.host field)
      env[QAD_URL]
      qad_settings.qad_url
    """
    if cli_url and cli_url.strip():
        return cli_url.strip()
    if source_options:
        login = source_options.get("login_url", "").strip()
        if login:
            return login
    if source_host and source_host.strip():
        return source_host.strip()
    env_url = os.environ.get("QAD_URL", "").strip()
    if env_url:
        return env_url
    if qad_settings:
        global_url = qad_settings.get("qad_url", "").strip()
        if global_url:
            return global_url
    return None


def resolve_headless(
    source_options: dict[str, str] | None = None,
    qad_settings: dict[str, str] | None = None,
) -> bool:
    """
    Resolve headless mode.

    Precedence:
      env[source_options.headless_env]
      env[QAD_HEADLESS]
      qad_settings.headless
      False
    """
    if source_options:
        env_name = source_options.get("headless_env", "").strip()
        if env_name:
            raw = os.environ.get(env_name)
            if raw is not None:
                return parse_bool(raw, default=False)

    raw = os.environ.get("QAD_HEADLESS")
    if raw is not None:
        return parse_bool(raw, default=False)

    if qad_settings:
        return parse_bool(qad_settings.get("headless"), default=False)

    return False


def resolve_username_env(
    source_options: dict[str, str] | None = None,
    qad_settings: dict[str, str] | None = None,
) -> str:
    """Return the name of the env var that holds the QAD username."""
    if source_options:
        name = source_options.get("username_env", "").strip()
        if name:
            return name
    if qad_settings:
        name = qad_settings.get("username_env", "").strip()
        if name:
            return name
    return "QAD_USERNAME"


def resolve_password_env(
    config_password_env: str = "",
    qad_settings: dict[str, str] | None = None,
) -> str:
    """Return the name of the env var that holds the QAD password."""
    if config_password_env and config_password_env.strip():
        return config_password_env.strip()
    if qad_settings:
        name = qad_settings.get("password_env", "").strip()
        if name:
            return name
    return "QAD_PASSWORD"


def resolve_browser_channel(
    source_options: dict[str, str] | None = None,
    qad_settings: dict[str, str] | None = None,
) -> str:
    """Return the Playwright browser channel to use."""
    if source_options:
        ch = source_options.get("browser_channel", "").strip()
        if ch:
            return ch
    if qad_settings:
        ch = qad_settings.get("browser_channel", "").strip()
        if ch:
            return ch
    return _DEFAULT_BROWSER_CHANNEL
