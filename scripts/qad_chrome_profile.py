"""
QAD Chrome Profile Utility

Manage the persistent Chromium browser profile used by the QAD Playwright downloader.

Commands:
  create    - Launch Chromium headed so you can log in and populate the profile.
  cleanup   - Remove the download staging directory (temp files only).
  reset     - Remove the entire profile directory (forces fresh login next time).
  paths     - Print resolved paths and key settings (no secrets).

All path resolution follows the same precedence as the downloader:
  source-row options → environment variable → qad_settings sheet → safe default.

Usage:
  python scripts/qad_chrome_profile.py create [--url URL] [--channel CHANNEL]
  python scripts/qad_chrome_profile.py cleanup
  python scripts/qad_chrome_profile.py reset
  python scripts/qad_chrome_profile.py paths
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _load_settings() -> dict[str, str]:
    """Load global QAD settings from settings.xlsx, silently returning {} on failure."""
    try:
        # Ensure the project root is on sys.path so src/ imports work.
        project_root = Path(__file__).resolve().parent.parent
        if str(project_root) not in sys.path:
            sys.path.insert(0, str(project_root))
        from src.downloaders.qad.settings import load_qad_settings
        return load_qad_settings()
    except Exception as exc:
        print(f"[warn] Could not load qad_settings from settings.xlsx: {exc}", file=sys.stderr)
        return {}


def _settings_file_path() -> Path:
    return Path(__file__).resolve().parent.parent / "config" / "settings.xlsx"


def _print_source(label: str, source: str) -> None:
    print(f"  {label:<28} {source}")


# ---------------------------------------------------------------------------
# Command: paths
# ---------------------------------------------------------------------------

def cmd_paths(qad_settings: dict[str, str]) -> None:
    from src.downloaders.qad.settings import (
        resolve_profile_dir,
        resolve_download_dir,
        resolve_qad_url,
        resolve_browser_channel,
    )

    profile_dir = resolve_profile_dir(qad_settings=qad_settings)
    download_dir = resolve_download_dir(qad_settings=qad_settings)
    qad_url = resolve_qad_url(qad_settings=qad_settings)
    channel = resolve_browser_channel(qad_settings=qad_settings)

    def _source_of_profile_dir() -> str:
        if os.environ.get("QAD_CHROME_PROFILE_DIR"):
            return "env QAD_CHROME_PROFILE_DIR"
        if qad_settings.get("profile_dir"):
            return "qad_settings.profile_dir"
        return "default (.runtime/browser-profiles/qad/chrome-profile)"

    def _source_of_download_dir() -> str:
        if os.environ.get("QAD_DOWNLOAD_DIR"):
            return "env QAD_DOWNLOAD_DIR"
        if qad_settings.get("download_dir"):
            return "qad_settings.download_dir"
        return "default (.runtime/browser-profiles/qad/downloads)"

    def _source_of_url() -> str:
        if os.environ.get("QAD_URL"):
            return "env QAD_URL"
        if qad_settings.get("qad_url"):
            return "qad_settings.qad_url"
        return "(not set)"

    settings_path = _settings_file_path()
    sheet_present = False
    if settings_path.exists():
        try:
            from openpyxl import load_workbook
            wb = load_workbook(settings_path, data_only=True)
            sheet_present = "qad_settings" in wb.sheetnames
        except Exception:
            pass

    print("QAD Chrome Profile Settings")
    print("=" * 50)
    print(f"  settings.xlsx path:          {settings_path}")
    print(f"  qad_settings sheet present:  {'yes' if sheet_present else 'no (using env/defaults)'}")
    print()
    print("Resolved paths:")
    print(f"  profile_dir:  {profile_dir}")
    print(f"  download_dir: {download_dir}")
    print()
    print("Resolved settings:")
    print(f"  qad_url:      {qad_url or '(not set)'}")
    print(f"  channel:      {channel}")
    print()
    print("Sources:")
    _print_source("profile_dir:", _source_of_profile_dir())
    _print_source("download_dir:", _source_of_download_dir())
    _print_source("qad_url:", _source_of_url())

    print()
    profile_exists = profile_dir.exists()
    download_exists = download_dir.exists()
    print(f"  profile_dir  exists: {'yes' if profile_exists else 'no'}")
    print(f"  download_dir exists: {'yes' if download_exists else 'no'}")


# ---------------------------------------------------------------------------
# Command: create
# ---------------------------------------------------------------------------

def cmd_create(qad_settings: dict[str, str], url: str | None, channel: str | None) -> None:
    from src.downloaders.qad.settings import (
        resolve_profile_dir,
        resolve_download_dir,
        resolve_qad_url,
        resolve_browser_channel,
    )

    profile_dir = resolve_profile_dir(qad_settings=qad_settings)
    download_dir = resolve_download_dir(qad_settings=qad_settings)
    launch_url = resolve_qad_url(qad_settings=qad_settings, cli_url=url) or "about:blank"
    browser_channel = channel or resolve_browser_channel(qad_settings=qad_settings)

    profile_dir.mkdir(parents=True, exist_ok=True)
    download_dir.mkdir(parents=True, exist_ok=True)

    print(f"Profile dir:  {profile_dir}")
    print(f"Download dir: {download_dir}")
    print(f"Browser:      {browser_channel}")
    print(f"Opening URL:  {launch_url}")
    print()
    print("A browser window will open. Log in, complete MFA if required, then close the browser.")
    print("The session will be saved in the profile directory for future automated use.")
    print()

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("ERROR: Playwright is not installed.", file=sys.stderr)
        print("  pip install playwright", file=sys.stderr)
        print("  python -m playwright install chromium", file=sys.stderr)
        sys.exit(1)

    with sync_playwright() as p:
        try:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                headless=False,
                accept_downloads=True,
                downloads_path=str(download_dir),
                channel=browser_channel if browser_channel != "chromium" else None,
            )
        except Exception as exc:
            print(f"ERROR: Failed to launch browser: {exc}", file=sys.stderr)
            print("Ensure Playwright browsers are installed:", file=sys.stderr)
            print("  python -m playwright install chromium", file=sys.stderr)
            sys.exit(1)

        page = context.pages[0] if context.pages else context.new_page()
        page.goto(launch_url)
        print("Browser opened. Close the browser window when you are finished logging in.")
        try:
            context.wait_for_event("close")
        except Exception:
            pass
        finally:
            try:
                context.close()
            except Exception:
                pass

    print("Browser closed. Chrome profile has been saved.")


# ---------------------------------------------------------------------------
# Command: cleanup
# ---------------------------------------------------------------------------

def cmd_cleanup(qad_settings: dict[str, str]) -> None:
    from src.downloaders.qad.settings import resolve_download_dir

    download_dir = resolve_download_dir(qad_settings=qad_settings)

    if not download_dir.exists():
        print(f"Download dir does not exist, nothing to clean: {download_dir}")
        return

    count = 0
    for item in download_dir.iterdir():
        if item.is_file():
            item.unlink()
            count += 1
        elif item.is_dir():
            shutil.rmtree(item)
            count += 1

    print(f"Cleaned {count} item(s) from: {download_dir}")


# ---------------------------------------------------------------------------
# Command: reset
# ---------------------------------------------------------------------------

def cmd_reset(qad_settings: dict[str, str]) -> None:
    from src.downloaders.qad.settings import resolve_profile_dir

    profile_dir = resolve_profile_dir(qad_settings=qad_settings)

    if not profile_dir.exists():
        print(f"Profile dir does not exist, nothing to reset: {profile_dir}")
        return

    confirm = input(f"This will permanently delete: {profile_dir}\nType 'yes' to confirm: ").strip()
    if confirm.lower() != "yes":
        print("Reset cancelled.")
        return

    shutil.rmtree(profile_dir)
    print(f"Profile directory removed: {profile_dir}")
    print("The next automation run will require a fresh login.")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    # Ensure project root is on sys.path regardless of where the script is called from.
    project_root = Path(__file__).resolve().parent.parent
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

    parser = argparse.ArgumentParser(
        prog="qad_chrome_profile",
        description="Manage the persistent Chrome profile used by the QAD Playwright downloader.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    create_p = sub.add_parser("create", help="Open browser headed to populate/refresh the profile.")
    create_p.add_argument("--url", default=None, help="QAD URL to open (overrides qad_settings.qad_url).")
    create_p.add_argument(
        "--channel",
        default=None,
        help="Playwright browser channel (e.g. chrome, msedge). Defaults to chromium.",
    )

    sub.add_parser("cleanup", help="Remove files from the download staging directory.")
    sub.add_parser("reset", help="Delete the entire Chrome profile directory.")
    sub.add_parser("paths", help="Print resolved paths and settings without secrets.")

    args = parser.parse_args()

    qad_settings = _load_settings()

    if args.command == "create":
        cmd_create(qad_settings, url=args.url, channel=args.channel)
    elif args.command == "cleanup":
        cmd_cleanup(qad_settings)
    elif args.command == "reset":
        cmd_reset(qad_settings)
    elif args.command == "paths":
        cmd_paths(qad_settings)


if __name__ == "__main__":
    main()
