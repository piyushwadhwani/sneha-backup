"""Log file browsing helpers for the UI."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass
class LogFile:
    name: str
    path: str
    size_bytes: int
    modified: str
    month: str = ""
    version: str = ""


def list_log_files(log_root: str = "logs", limit: int = 50) -> list[LogFile]:
    """Return recent log files sorted newest-first."""
    root = Path(log_root)
    if not root.exists():
        return []
    files: list[LogFile] = []
    for p in sorted(root.rglob("*.log"), key=lambda f: f.stat().st_mtime, reverse=True):
        stat = p.stat()
        mtime = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
        parts = p.relative_to(root).parts
        month = f"{parts[0]}-{parts[1]}" if len(parts) >= 2 else ""
        version = parts[2][:2] if len(parts) >= 3 else ""
        files.append(LogFile(
            name=p.name, path=str(p), size_bytes=stat.st_size,
            modified=mtime, month=month, version=version,
        ))
        if len(files) >= limit:
            break
    return files


def read_log_tail(log_path: str, n_lines: int = 200) -> str:
    """Return the last n_lines of a log file."""
    p = Path(log_path)
    if not p.is_file():
        return f"Log file not found: {log_path}"
    try:
        with p.open("r", encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
        return "".join(lines[-n_lines:])
    except OSError as exc:
        return f"Could not read log: {exc}"


def read_log_full(log_path: str) -> str:
    p = Path(log_path)
    if not p.is_file():
        return f"Log file not found: {log_path}"
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"Could not read log: {exc}"
