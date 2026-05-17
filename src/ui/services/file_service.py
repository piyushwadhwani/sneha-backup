"""File/directory status helpers used by the UI."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any


@dataclass
class FileStatus:
    name: str
    path: str
    exists: bool
    size_bytes: int = 0
    modified: str = ""
    row_count: int | None = None
    note: str = ""

    @property
    def size_kb(self) -> float:
        return round(self.size_bytes / 1024, 1)


def scan_directory(directory: str, filenames: list[str]) -> list[FileStatus]:
    """Return FileStatus for each expected filename in directory."""
    d = Path(directory)
    results: list[FileStatus] = []
    for name in filenames:
        p = d / name
        if p.exists():
            stat = p.stat()
            mtime = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
            results.append(FileStatus(
                name=name, path=str(p), exists=True,
                size_bytes=stat.st_size, modified=mtime,
            ))
        else:
            results.append(FileStatus(name=name, path=str(p), exists=False))
    return results


def scan_raw_temp(config: dict[str, Any]) -> list[FileStatus]:
    directory = config["paths"].get("raw_temp_month_dir", "")
    filenames = _enabled_filenames(config)
    return scan_directory(directory, filenames) + _optional_misship_status(directory)


def scan_raw(config: dict[str, Any]) -> list[FileStatus]:
    directory = config["paths"].get("raw_month_dir", "")
    filenames = _enabled_filenames(config)
    return scan_directory(directory, filenames) + _optional_misship_status(directory)


def _optional_misship_status(directory: str) -> list[FileStatus]:
    """Include misship.xlsx in the scan only when it exists.

    Misship is upload-only and optional — months without any misship invoices
    won't have the file, so we don't surface a red 'missing' row for it.
    """
    from src.ui.services.misship_service import MISSHIP_RAW_FILENAME
    if not directory:
        return []
    p = Path(directory) / MISSHIP_RAW_FILENAME
    if not p.is_file():
        return []
    stat = p.stat()
    return [FileStatus(
        name=MISSHIP_RAW_FILENAME,
        path=str(p),
        exists=True,
        size_bytes=stat.st_size,
        modified=datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
        note="optional",
    )]


def _enabled_filenames(config: dict[str, Any]) -> list[str]:
    sources = config.get("download_sources", {})
    names = [
        v["dest_filename"]
        for v in sources.values()
        if v.get("enabled") and v.get("dest_filename")
    ]
    if names:
        return names
    paths = config.get("paths", {})
    return [
        paths.get("revenue_filename", "revenue.xlsx"),
        paths.get("backlog_filename", "order_backlog.xlsx"),
        paths.get("gl_filename", "gl_transactions.xlsx"),
    ]


def read_promote_log(config: dict[str, Any]) -> dict | None:
    raw_dir = config["paths"].get("raw_month_dir", "")
    p = Path(raw_dir) / "promote_log.json"
    if not p.is_file():
        return None
    try:
        with p.open("r", encoding="utf-8") as fh:
            entries = json.load(fh)
        if isinstance(entries, list) and entries:
            return entries[-1]
    except (json.JSONDecodeError, OSError):
        pass
    return None


def read_last_manifest(config: dict[str, Any]) -> dict | None:
    year, month_num = config["month"].split("-")
    output_month_dir = Path(config["paths"].get("output_root", "output")) / year / month_num
    if not output_month_dir.exists():
        return None
    best_n, best_data = 0, None
    for vdir in output_month_dir.iterdir():
        if not vdir.is_dir() or not vdir.name.startswith("v"):
            continue
        try:
            n = int(vdir.name[1:])
        except ValueError:
            continue
        meta = vdir / "report_meta.json"
        if meta.is_file() and n > best_n:
            try:
                with meta.open("r", encoding="utf-8") as fh:
                    best_data = json.load(fh)
                best_n = n
            except (json.JSONDecodeError, OSError):
                pass
    return best_data


def list_output_versions(config: dict[str, Any]) -> list[dict]:
    """Return list of run version summaries for the selected month."""
    year, month_num = config["month"].split("-")
    output_month_dir = Path(config["paths"].get("output_root", "output")) / year / month_num
    rows: list[dict] = []
    if not output_month_dir.exists():
        return rows
    for vdir in sorted(output_month_dir.iterdir()):
        if not vdir.is_dir() or not vdir.name.startswith("v"):
            continue
        meta_file = vdir / "report_meta.json"
        if not meta_file.is_file():
            continue
        try:
            with meta_file.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
            rows.append({
                "version": f"v{data.get('run_version', '?')}",
                "run_at": (data.get("run_timestamp", "") or "")[:19],
                "revenue": data.get("control_totals", {}).get("month_revenue", 0),
                "ytd_revenue": data.get("control_totals", {}).get("ytd_revenue", 0),
                "path": str(vdir),
            })
        except (json.JSONDecodeError, OSError, TypeError):
            continue
    return rows


def get_output_files(config: dict[str, Any]) -> list[FileStatus]:
    """List files in the current output version directory."""
    out_dir = Path(config["paths"].get("output_version_dir", ""))
    if not out_dir.exists():
        return []
    results: list[FileStatus] = []
    for f in sorted(out_dir.iterdir()):
        if f.is_file():
            stat = f.stat()
            mtime = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
            results.append(FileStatus(
                name=f.name, path=str(f), exists=True,
                size_bytes=stat.st_size, modified=mtime,
            ))
    return results
