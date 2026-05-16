"""Thin wrapper around src.config / src.config_loader for the UI layer."""
from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any

# Project root is four levels up: src/ui/services/config_service.py
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent


@contextmanager
def _project_cwd():
    """Temporarily change cwd to project root for relative-path config loading."""
    old = os.getcwd()
    try:
        os.chdir(str(PROJECT_ROOT))
        yield
    finally:
        os.chdir(old)


def get_project_root() -> Path:
    return PROJECT_ROOT


def load_pipeline_config(settings_path: str = "config/settings.xlsx") -> dict[str, Any]:
    """Return pipeline config as a plain dict (same structure the CLI uses)."""
    import sys
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from src.config_loader import load_settings
    with _project_cwd():
        return load_settings(settings_path)


def validate_pipeline_config(settings_path: str = "config/settings.xlsx") -> list[str]:
    """Return list of validation error strings (empty = valid)."""
    import sys
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from src.config import ConfigError, load_config, validate_config
    with _project_cwd():
        try:
            cfg = load_config(settings_path)
            return validate_config(cfg)
        except ConfigError as exc:
            return [str(exc)]
        except Exception as exc:
            return [f"Unexpected error: {exc}"]


def render_pipeline_config(settings_path: str = "config/settings.xlsx") -> str:
    """Return human-readable YAML of resolved config (for display only)."""
    import sys
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from src.config import ConfigError, load_config, render_config
    with _project_cwd():
        try:
            cfg = load_config(settings_path)
            return render_config(cfg)
        except Exception as exc:
            return f"Error loading config: {exc}"


def get_available_months(config: dict[str, Any]) -> list[str]:
    """Return YYYY-MM strings for the month dropdown.

    Union of:
      - finalized months (have data/finalized/YYYY/MM/finalized_meta.json)
      - raw months (have a folder under data/raw/YYYY/MM/)
      - the month currently configured in settings
      - today's month and the next month (so downloads can target a fresh
        month before its raw folder exists)
    """
    import sys
    from datetime import date
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from src.utils import list_finalized_months, list_raw_months
    with _project_cwd():
        try:
            finalized = list_finalized_months(config)
        except Exception:
            finalized = []
        try:
            raw = list_raw_months(config)
        except Exception:
            raw = []

    today = date.today()
    current_month_str = f"{today.year:04d}-{today.month:02d}"
    next_year = today.year + (1 if today.month == 12 else 0)
    next_month_num = 1 if today.month == 12 else today.month + 1
    next_month_str = f"{next_year:04d}-{next_month_num:02d}"

    configured = config.get("month", "")
    pool: set[str] = set(finalized) | set(raw) | {current_month_str, next_month_str}
    if configured:
        pool.add(configured)

    return sorted(pool, reverse=True)


def patch_config_month(config: dict[str, Any], month: str) -> dict[str, Any]:
    """Return a deep copy of config with month overridden and ALL derived paths
    + run_version recomputed for the new month.

    Delegates to src.config._derive_paths / _resolve_run_version so this stays
    consistent with the canonical loaders.
    """
    import sys, copy
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from src.config import (
        ConfigError,
        MONTH_PATTERN,
        _derive_paths,
        _resolve_run_version,
    )

    if not MONTH_PATTERN.fullmatch(month):
        raise ConfigError(f"month must use YYYY-MM format (got '{month}').")

    cfg = copy.deepcopy(config)
    cfg["month"] = month

    with _project_cwd():
        output_root = Path(cfg["paths"]["output_root"])
        run_version = _resolve_run_version("auto", output_root, month)
        cfg["run_version"] = run_version
        # cfg["paths"] already contains all the location keys _derive_paths needs.
        # _derive_paths copies them, then overwrites the month/version-derived keys.
        cfg["paths"] = _derive_paths(cfg["paths"], month, run_version)

    return cfg
