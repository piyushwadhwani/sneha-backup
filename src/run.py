from __future__ import annotations

import shutil
import sys
from datetime import datetime
from pathlib import Path

from colorama import Fore, Style, init

from config_loader import ConfigError, load_settings


init(autoreset=True)


def promote_raw_data() -> None:
    config = load_settings()
    paths = config["paths"]
    source_dir = Path(paths["raw_temp_month_dir"])
    target_dir = Path(paths["raw_month_dir"])
    snapshot_dir = Path(paths["snapshot_dir"])

    expected_files = [
        source_dir / paths["revenue_filename"],
        source_dir / paths["backlog_filename"],
        source_dir / paths["gl_filename"],
    ]
    missing_files = [path.name for path in expected_files if not path.exists()]
    if missing_files:
        print(Fore.RED + "Cannot promote raw data.")
        print(f"Missing files in {source_dir}: {', '.join(missing_files)}")
        return

    target_dir.mkdir(parents=True, exist_ok=True)
    snapshot_dir.mkdir(parents=True, exist_ok=True)

    for file_path in expected_files:
        shutil.copy2(file_path, target_dir / file_path.name)

    for mapping_name in ["customer_mapping.xlsx", "account_mapping.xlsx", "item_mapping.xlsx", "site_mapping.xlsx"]:
        mapping_path = Path("mappings/current") / mapping_name
        if mapping_path.exists():
            shutil.copy2(mapping_path, snapshot_dir / mapping_name)

    print(Fore.GREEN + f"Promoted raw files into {target_dir}")
    print(Fore.GREEN + f"Saved mapping snapshot into {snapshot_dir}")


def run_full_pipeline() -> None:
    config = load_settings()
    paths = config["paths"]
    output_dirs = [
        Path(paths["curated_version_dir"]),
        Path(paths["readable_version_dir"]),
        Path(paths["output_version_dir"]),
    ]
    for directory in output_dirs:
        directory.mkdir(parents=True, exist_ok=True)

    log_path = Path(paths["log_path"])
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(f"[{datetime.now().isoformat(timespec='seconds')}] Scaffold pipeline run prepared.\n")

    print(Fore.GREEN + f"Prepared run folders for v{config['run_version']}")
    print(Fore.GREEN + f"Run log: {log_path}")
    print(Fore.YELLOW + "The transformation pipeline has not been implemented yet in this bootstrap scaffold.")


def finalize_month() -> None:
    config = load_settings()
    paths = config["paths"]
    raw_month_dir = Path(paths["raw_month_dir"])
    finalized_month_dir = Path(paths["finalized_month_dir"])
    finalized_month_dir.mkdir(parents=True, exist_ok=True)

    copied_any = False
    for raw_file in [
        Path(paths["raw_revenue_path"]),
        Path(paths["raw_backlog_path"]),
        Path(paths["raw_gl_path"]),
    ]:
        if raw_file.exists():
            shutil.copy2(raw_file, finalized_month_dir / raw_file.name)
            copied_any = True

    if copied_any:
        print(Fore.GREEN + f"Copied current raw files from {raw_month_dir} into {finalized_month_dir}")
    else:
        print(Fore.YELLOW + f"No raw files were found in {raw_month_dir}; created {finalized_month_dir} only.")


def menu() -> None:
    print(Style.BRIGHT + "Reporting Automation")
    print("1. Promote raw data")
    print("2. Run full pipeline")
    print("3. Finalize this month")
    print("4. Exit")
    choice = input("Choose an option: ").strip()

    actions = {
        "1": promote_raw_data,
        "2": run_full_pipeline,
        "3": finalize_month,
    }
    action = actions.get(choice)
    if action is None:
        return
    action()


def main(argv: list[str] | None = None) -> int:
    argv = argv or sys.argv[1:]
    command = argv[0] if argv else "menu"

    try:
        if command == "menu":
            menu()
        elif command == "promote":
            promote_raw_data()
        elif command == "run":
            run_full_pipeline()
        elif command == "finalize":
            finalize_month()
        else:
            print(Fore.RED + f"Unknown command: {command}")
            return 1
    except ConfigError as exc:
        print(Fore.RED + str(exc))
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())