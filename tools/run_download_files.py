"""
Standalone download runner for monthly raw files.

This script is intentionally separate from the e2e pipeline runner so download
can be executed directly without interacting with --skip-download / --include-download
flags used by integration tests.

Usage examples
--------------
  python tools/run_download_files.py
  python tools/run_download_files.py --month 2026-04
  python tools/run_download_files.py --file revenue order_backlog
  python tools/run_download_files.py --qad-report customer_open_orders
  python tools/run_download_files.py --settings config/settings.xlsx --verbose

Exit codes
----------
  0  complete / all_manual
  1  partial / failed
  2  argument or config error
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Optional


# Support direct execution: python tools/run_download_files.py
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))


from src.config_loader import load_settings
from src.download import patch_download_month_paths, run_download


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_download_files",
        description="Run only the download stage for the reporting pipeline.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--settings",
        default="config/settings.xlsx",
        help="Path to settings.xlsx file (default: config/settings.xlsx)",
    )
    parser.add_argument(
        "--month",
        default=None,
        help="Report month in YYYY-MM. Defaults to month from settings.",
    )
    parser.add_argument(
        "--file",
        nargs="+",
        help=(
            "Download specific file key(s) only, e.g. revenue order_backlog "
            "or any custom key from Download Sources."
        ),
    )
    parser.add_argument(
        "--qad-report",
        "--qad_report",
        dest="qad_report",
        help=(
            "Download exactly one qad_report by file key from Download Sources. "
            "Cannot be combined with --file."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Print resolved settings/month/files and exit without downloading.",
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        default=False,
        help="Print resolved download source details before execution.",
    )
    return parser


def _validate_month(month: str) -> bool:
    return bool(re.fullmatch(r"\d{4}-\d{2}", month))


def main(argv: Optional[list[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.file and args.qad_report:
        parser.error("Use either --file or --qad-report, not both.")
        return 2

    try:
        config = load_settings(args.settings)
    except Exception as exc:
        print(f"Config load failed: {exc}")
        return 2

    month = args.month or str(config.get("month", "")).strip()
    if not month:
        print("No report month found. Set --month or provide month in settings.")
        return 2
    if not _validate_month(month):
        print(f"Invalid month '{month}'. Expected format: YYYY-MM")
        return 2

    selected_files = args.file
    if args.qad_report:
        download_sources = config.get("download_sources", {})
        src_cfg = download_sources.get(args.qad_report)
        if src_cfg is None:
            available_reports = sorted(
                key
                for key, cfg in download_sources.items()
                if str(cfg.get("source_type", "")) == "qad_report"
            )
            available_msg = ", ".join(available_reports) if available_reports else "none"
            print(
                f"Unknown qad_report key '{args.qad_report}'. "
                f"Available qad_report keys: {available_msg}."
            )
            return 2
        if str(src_cfg.get("source_type", "")) != "qad_report":
            print(
                f"File key '{args.qad_report}' is source_type="
                f"'{src_cfg.get('source_type')}', not 'qad_report'."
            )
            return 2
        selected_files = [args.qad_report]

    patch_download_month_paths(config, month)

    if args.verbose or args.dry_run:
        print("Download runner context")
        print(f"  settings: {args.settings}")
        print(f"  month: {month}")
        print(f"  raw_temp_month_dir: {config['paths']['raw_temp_month_dir']}")
        if selected_files:
            print(f"  selected_files: {selected_files}")
        else:
            print("  selected_files: enabled keys from Download Sources")

    if args.verbose:
        download_sources = config.get("download_sources", {})
        print("  configured download sources:")
        for key in sorted(download_sources.keys()):
            src = download_sources.get(key, {})
            print(
                f"    - {key}: enabled={bool(src.get('enabled', False))} "
                f"source_type={src.get('source_type', 'manual')}"
            )

    if args.dry_run:
        print("Dry-run enabled. No downloads executed.")
        return 0

    try:
        summary = run_download(month, config, files=selected_files)
    except Exception as exc:
        print(f"Download run failed: {exc}")
        return 1

    print(f"\nOverall status: {summary.overall_status}")
    if summary.overall_status in {"complete", "all_manual"}:
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
