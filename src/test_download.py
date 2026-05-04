from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Support direct execution: python src/test_download.py
if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config_loader import ConfigError, load_settings
from src.download import patch_download_month_paths, run_download


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Test download trigger for all or selected report files."
    )
    parser.add_argument("--month", required=False, help="YYYY-MM (defaults to settings value)")
    parser.add_argument(
        "--file",
        action="append",
        choices=["revenue", "order_backlog", "gl_transactions"],
        help="Run download test for specific file key. Repeat to include multiple.",
    )
    args = parser.parse_args(argv)

    try:
        config = load_settings()
    except ConfigError as exc:
        print(f"Configuration error: {exc}")
        return 1

    month = args.month or config["month"]
    patch_download_month_paths(config, month)
    selected_files = args.file if args.file else None

    print(f"Running download test for month {month}...")
    summary = run_download(month, config, files=selected_files)
    print(f"Download test finished. Status: {summary.overall_status}")

    return 1 if summary.overall_status == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
