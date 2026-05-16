from __future__ import annotations

import argparse
import json
import os
import sys
import shutil
from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from src.config_loader import ConfigError, MONTH_PATTERN, load_settings
    from src.utils import ensure_dir, format_table, sha256_file
else:
    from .config_loader import ConfigError, MONTH_PATTERN, load_settings
    from .utils import ensure_dir, format_table, sha256_file


class SnapshotExistsError(Exception):
    pass


# All known mapping files, in preferred snapshot order.
# A file is "enabled" if it physically exists in mappings/current/.
# Missing files produce a warning, not an error, so the pipeline can run
# during development when not all mappings are ready yet.
ALL_MAPPING_FILES = [
    "customer_mapping.xlsx",
    "account_mapping.xlsx",
    "item_mapping.xlsx",
    "site_mapping.xlsx",
    "ItemGroupMapping.xlsx",
    "BillToExclude.xlsx",
    "CustTypeMapping.xlsx",
]

# Legacy aliases kept for backward compatibility
REQUIRED_MAPPING_FILES = ALL_MAPPING_FILES  # no longer strictly required
OPTIONAL_MAPPING_FILES: list[str] = []


def _resolve_mappings_current(config: dict) -> Path:
    paths = config["paths"]
    current_dir = paths.get("mappings_current")
    if current_dir:
        return Path(current_dir)

    configured_mapping_paths = [paths.get(key) for key in ("customer_mapping", "account_mapping", "item_mapping", "site_mapping")]
    existing_values = [Path(value) for value in configured_mapping_paths if value]
    if existing_values:
        parents = {path.parent for path in existing_values}
        if len(parents) == 1:
            return existing_values[0].parent

    return Path("mappings") / "current"


def _row_count(workbook_path: Path) -> int:
    workbook = load_workbook(workbook_path, read_only=True, data_only=True)
    try:
        worksheet = workbook.active
        if worksheet is None:
            return 0
        return max(worksheet.max_row - 1, 0)
    finally:
        workbook.close()


def _existing_snapshot_timestamp(snap_dir: Path) -> str:
    meta_path = snap_dir / "snapshot_meta.json"
    if meta_path.exists():
        try:
            with meta_path.open("r", encoding="utf-8") as handle:
                metadata = json.load(handle)
            timestamp = metadata.get("snapshot_timestamp")
            if timestamp:
                return str(timestamp)
        except (json.JSONDecodeError, OSError):
            pass

    latest_mtime = max((path.stat().st_mtime for path in snap_dir.glob("*.xlsx")), default=None)
    if latest_mtime is None:
        return "unknown"
    return datetime.fromtimestamp(latest_mtime).isoformat(timespec="seconds")


def _set_read_only_recursive(snap_dir: Path) -> None:
    if os.name == "nt":
        return

    paths = [snap_dir]
    paths.extend(sorted(snap_dir.rglob("*")))
    for path in paths:
        try:
            path.chmod(0o555)
        except OSError as exc:
            print(f"Warning: failed to set read-only permissions on {path}: {exc}")


def _set_writable_recursive(snap_dir: Path) -> None:
    """Restore write permissions on a read-only snapshot directory before overwriting."""
    if os.name == "nt":
        return
    if not snap_dir.exists():
        return

    paths = [snap_dir]
    paths.extend(sorted(snap_dir.rglob("*")))
    for path in paths:
        try:
            path.chmod(0o755)
        except OSError as exc:
            print(f"Warning: failed to restore write permissions on {path}: {exc}")


def run_snapshot(month: str, config: dict, overwrite: bool = False) -> dict:
    if not MONTH_PATTERN.fullmatch(month):
        raise ConfigError("Month must use YYYY-MM format.")

    year, month_number = month.split("-")
    paths = config["paths"]
    src_dir = _resolve_mappings_current(config)
    snap_dir = Path(paths["snapshot_dir"])

    existing_workbooks = sorted(snap_dir.glob("*.xlsx")) if snap_dir.exists() else []
    if existing_workbooks:
        existing_timestamp = _existing_snapshot_timestamp(snap_dir)
        if overwrite:
            print(f"Warning: overwriting existing snapshot for {month} (created {existing_timestamp}).")
        else:
            raise SnapshotExistsError(
                f"Snapshot already exists for {month} (created {existing_timestamp}). "
                "Pass --overwrite to replace it."
            )

    # Only snapshot files that actually exist; warn about missing ones.
    files_to_snapshot = [name for name in ALL_MAPPING_FILES if (src_dir / name).is_file()]
    missing_files = [name for name in ALL_MAPPING_FILES if not (src_dir / name).is_file()]

    if not files_to_snapshot:
        raise FileNotFoundError(
            f"No mapping files found in {src_dir}. "
            "Add at least one mapping file (e.g. customer_mapping.xlsx) before snapshotting."
        )
    if missing_files:
        print(
            f"Warning: {len(missing_files)} mapping file(s) not found and will be skipped: "
            + ", ".join(missing_files)
        )

    ensure_dir(str(snap_dir))
    _set_writable_recursive(snap_dir)  # restore write permissions if previously locked
    snapshot_timestamp = datetime.now().isoformat(timespec="seconds")
    files_meta: dict[str, dict[str, int | str]] = {}

    for file_name in files_to_snapshot:
        source_path = src_dir / file_name
        destination_path = snap_dir / file_name
        shutil.copy2(source_path, destination_path)

        files_meta[file_name] = {
            "sha256": sha256_file(str(destination_path)),
            "size_bytes": destination_path.stat().st_size,
            "rows": _row_count(destination_path),
        }

    snapshot_meta = {
        "month": month,
        "snapshot_timestamp": snapshot_timestamp,
        "created_by": "pipeline_snapshot",
        "files": files_meta,
    }

    meta_path = snap_dir / "snapshot_meta.json"
    with meta_path.open("w", encoding="utf-8") as handle:
        json.dump(snapshot_meta, handle, indent=2)
        handle.write("\n")

    _set_read_only_recursive(snap_dir)

    summary_rows = [
        [file_name, meta["rows"], str(meta["sha256"])[:12]]
        for file_name, meta in files_meta.items()
    ]
    print(format_table(["File", "Rows", "SHA256"], summary_rows))

    return snapshot_meta


def _config_for_month(month: str) -> dict:
    config = load_settings()
    year, month_number = month.split("-")
    runtime_config = dict(config)
    runtime_paths = dict(config["paths"])
    runtime_paths["snapshot_dir"] = str(Path("mappings") / "snapshots" / year / month_number)

    mapping_candidates = [
        runtime_paths.get("customer_mapping"),
        runtime_paths.get("account_mapping"),
        runtime_paths.get("item_mapping"),
        runtime_paths.get("site_mapping"),
    ]
    existing_values = [Path(value) for value in mapping_candidates if value]
    if existing_values:
        runtime_paths["mappings_current"] = str(existing_values[0].parent)

    runtime_config["month"] = month
    runtime_config["paths"] = runtime_paths
    return runtime_config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create a read-only mapping snapshot for a report month.")
    parser.add_argument("--month", required=True, help="Month to snapshot in YYYY-MM format.")
    args = parser.parse_args(argv)

    if not MONTH_PATTERN.fullmatch(args.month):
        parser.error("--month must use YYYY-MM format.")

    try:
        run_snapshot(args.month, _config_for_month(args.month))
    except (ConfigError, FileNotFoundError, SnapshotExistsError) as exc:
        print(str(exc))
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())