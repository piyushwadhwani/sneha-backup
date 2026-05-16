from __future__ import annotations

import hashlib
import json
import logging
import sys
from pathlib import Path


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def setup_logger(log_path: str) -> logging.Logger:
    log_file = Path(log_path)
    log_file.parent.mkdir(parents=True, exist_ok=True)

    logger_name = f"reporting_automation.{log_file.as_posix()}"
    logger = logging.getLogger(logger_name)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    if logger.handlers:
        return logger

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setLevel(logging.INFO)
    stream_handler.setFormatter(logging.Formatter("%(message)s"))

    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)
    return logger


def ensure_dir(path: str) -> None:
    Path(path).mkdir(parents=True, exist_ok=True)


def format_table(headers: list, rows: list[list]) -> str:
    normalized_rows = [["" if value is None else str(value) for value in row] for row in rows]
    normalized_headers = [str(header) for header in headers]
    widths = [len(header) for header in normalized_headers]

    for row in normalized_rows:
        for index, value in enumerate(row):
            widths[index] = max(widths[index], len(value))

    def build_row(values: list[str]) -> str:
        cells = [value.ljust(widths[index]) for index, value in enumerate(values)]
        return f"| {' | '.join(cells)} |"

    separator = "+-" + "-+-".join("-" * width for width in widths) + "-+"
    lines = [separator, build_row(normalized_headers), separator]
    lines.extend(build_row(row) for row in normalized_rows)
    lines.append(separator)
    return "\n".join(lines)


def list_finalized_months(config: dict) -> list[str]:
    finalized_root = Path(config["paths"]["finalized_root"])
    months: list[str] = []

    if not finalized_root.exists():
        return months

    for year_dir in sorted(finalized_root.iterdir()):
        if not year_dir.is_dir() or not year_dir.name.isdigit() or len(year_dir.name) != 4:
            continue

        for month_dir in sorted(year_dir.iterdir()):
            if not month_dir.is_dir() or not month_dir.name.isdigit() or len(month_dir.name) != 2:
                continue

            meta_path = month_dir / "finalized_meta.json"
            if not meta_path.is_file():
                continue

            try:
                with meta_path.open("r", encoding="utf-8") as handle:
                    json.load(handle)
            except (json.JSONDecodeError, OSError):
                continue

            months.append(f"{year_dir.name}-{month_dir.name}")

    return sorted(months)


def list_raw_months(config: dict) -> list[str]:
    """Return YYYY-MM strings for every month folder present under data/raw/."""
    raw_root = Path(config["paths"].get("raw_root", "data/raw"))
    months: list[str] = []

    if not raw_root.exists():
        return months

    for year_dir in sorted(raw_root.iterdir()):
        if not year_dir.is_dir() or not year_dir.name.isdigit() or len(year_dir.name) != 4:
            continue
        for month_dir in sorted(year_dir.iterdir()):
            if not month_dir.is_dir() or not month_dir.name.isdigit() or len(month_dir.name) != 2:
                continue
            months.append(f"{year_dir.name}-{month_dir.name}")

    return sorted(months)