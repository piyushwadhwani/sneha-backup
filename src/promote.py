from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook

if __package__ in {None, ""}:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from src.utils import format_table, sha256_file
else:
    from .utils import format_table, sha256_file


class PromoteError(Exception):
    pass


@dataclass
class PromoteResult:
    status: str          # 'promoted' | 'no_change' | 'cancelled'
    promote_number: int
    files: dict
    dst_dir: str
    promote_log_path: str


def _row_count_xlsx(path: Path) -> int:
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.active
        return max((ws.max_row or 1) - 1, 0)
    finally:
        wb.close()


def _enabled_filenames(config: dict) -> list[str]:
    """
    Return the dest_filename for every enabled download source in settings.xlsx.
    Falls back to the legacy revenue/backlog/gl path keys only if no enabled
    sources with a dest_filename are configured.
    """
    sources = config.get("download_sources", {})
    names = [
        v["dest_filename"]
        for v in sources.values()
        if v.get("enabled") and v.get("dest_filename")
    ]
    if names:
        return names
    # Legacy fallback for manual-only setups
    paths = config["paths"]
    return [
        paths["revenue_filename"],
        paths["backlog_filename"],
        paths["gl_filename"],
    ]


def run_promote(month: str, config: dict, force: bool = False) -> PromoteResult:
    paths = config["paths"]
    src_dir = Path(paths["raw_temp_month_dir"])
    dst_dir = Path(paths["raw_month_dir"])
    filenames = _enabled_filenames(config)

    # STEP 2: Validate source
    if not src_dir.exists():
        raise PromoteError(
            f"Source directory not found: {src_dir}\n"
            "Place the following files in that directory and try again:\n"
            + "\n".join(f"  - {name}" for name in filenames)
        )

    missing = [name for name in filenames if not (src_dir / name).is_file()]
    if missing:
        raise PromoteError(
            f"Missing files in {src_dir}:\n"
            + "\n".join(f"  - {name}" for name in missing)
            + f"\nPlace all required files in {src_dir} and try again."
        )

    # Misship.xlsx is upload-only and optional — include it in the promote
    # batch when present, ignore it when absent. Months without any misship
    # invoices simply don't produce a file.
    from src.ui.services.misship_service import MISSHIP_RAW_FILENAME
    if (src_dir / MISSHIP_RAW_FILENAME).is_file() and MISSHIP_RAW_FILENAME not in filenames:
        filenames = list(filenames) + [MISSHIP_RAW_FILENAME]

    # STEP 3: Source file stats
    src_stats: dict[str, dict] = {}
    for name in filenames:
        src_path = src_dir / name
        stat = src_path.stat()
        src_stats[name] = {
            "sha256": sha256_file(str(src_path)),
            "size_bytes": stat.st_size,
            "row_count": _row_count_xlsx(src_path),
            "mtime": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
        }

    # STEP 4: Load existing promote_log.json
    promote_log_path = dst_dir / "promote_log.json"
    history: list[dict] = []
    promote_number = 1
    if promote_log_path.exists():
        try:
            with promote_log_path.open("r", encoding="utf-8") as fh:
                existing_log = json.load(fh)
            history = existing_log if isinstance(existing_log, list) else []
            promote_number = max((e.get("promote_number", 0) for e in history), default=0) + 1
        except (json.JSONDecodeError, OSError):
            history = []
            promote_number = 1

    # STEP 5: Diff with existing raw/
    diff: dict[str, str] = {}
    dst_row_counts: dict[str, int] = {}
    if dst_dir.exists():
        for name in filenames:
            dst_path = dst_dir / name
            if not dst_path.is_file():
                diff[name] = "NEW"
                dst_row_counts[name] = 0
            else:
                dst_sha = sha256_file(str(dst_path))
                if dst_sha == src_stats[name]["sha256"]:
                    diff[name] = "UNCHANGED"
                else:
                    diff[name] = "CHANGED"
                    dst_row_counts[name] = _row_count_xlsx(dst_path)
    else:
        for name in filenames:
            diff[name] = "NEW"
            dst_row_counts[name] = 0

    # Print diff table
    diff_rows = []
    for name in filenames:
        old_rc = dst_row_counts.get(name, 0)
        new_rc = src_stats[name]["row_count"]
        diff_rows.append([name, diff[name], str(old_rc), str(new_rc)])
    print(format_table(["File", "Status", "Old Rows", "New Rows"], diff_rows))

    if all(d == "UNCHANGED" for d in diff.values()) and not force:
        print("All files identical. Nothing to promote.")
        return PromoteResult(
            status="no_change",
            promote_number=promote_number - 1,
            files=src_stats,
            dst_dir=str(dst_dir),
            promote_log_path=str(promote_log_path),
        )

    # STEP 6: Confirm
    if not force:
        answer = input(
            f"Promote to {dst_dir}? This will overwrite existing files. (yes/no): "
        ).strip().lower()
        if answer != "yes":
            return PromoteResult(
                status="cancelled",
                promote_number=promote_number,
                files=src_stats,
                dst_dir=str(dst_dir),
                promote_log_path=str(promote_log_path),
            )

    # STEP 7: Copy files
    os.makedirs(dst_dir, exist_ok=True)
    for name in filenames:
        src_path = src_dir / name
        dst_path = dst_dir / name
        shutil.copy2(src_path, dst_path)
        dst_sha = sha256_file(str(dst_path))
        if dst_sha != src_stats[name]["sha256"]:
            raise PromoteError(
                f"Integrity check failed after copying {name}: SHA256 mismatch."
            )

    # STEP 8: Write promote_log.json
    log_entry = {
        "promote_number": promote_number,
        "promoted_at": datetime.now().isoformat(timespec="seconds"),
        "month": month,
        "files": {
            name: {
                "sha256": src_stats[name]["sha256"],
                "size_bytes": src_stats[name]["size_bytes"],
                "row_count": src_stats[name]["row_count"],
                "status": diff[name],
            }
            for name in filenames
        },
    }
    history.append(log_entry)
    with promote_log_path.open("w", encoding="utf-8") as fh:
        json.dump(history, fh, indent=2)
        fh.write("\n")

    # STEP 9: Print summary
    summary_rows = [
        [name, str(src_stats[name]["row_count"]), diff[name]]
        for name in filenames
    ]
    print(format_table(["File", "Rows", "Status"], summary_rows))
    print(f"Promoted {len(filenames)} file(s) to {dst_dir} (promote #{promote_number}).")

    return PromoteResult(
        status="promoted",
        promote_number=promote_number,
        files=src_stats,
        dst_dir=str(dst_dir),
        promote_log_path=str(promote_log_path),
    )
