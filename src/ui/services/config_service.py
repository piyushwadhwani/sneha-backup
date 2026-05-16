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
    """Return YYYY-MM strings for every finalized month plus the current month."""
    import sys
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from src.utils import list_finalized_months
    with _project_cwd():
        try:
            finalized = list_finalized_months(config)
        except Exception:
            finalized = []
    current = config.get("month", "")
    all_months = sorted(set(finalized) | ({current} if current else set()), reverse=True)
    return all_months


def patch_config_month(config: dict[str, Any], month: str) -> dict[str, Any]:
    """Return a shallow copy of config with month overridden and paths re-derived."""
    import sys, copy
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    cfg = copy.deepcopy(config)
    cfg["month"] = month
    year, mon = month.split("-")
    p = cfg["paths"]
    # Re-derive month-scoped paths (mirrors _derive_paths in config.py)
    raw_root = p.get("raw_root", "data/raw")
    raw_temp_root = p.get("raw_temp_root", "data/raw_temp")
    curated_root = p.get("curated_root", "data/curated")
    output_root = p.get("output_root", "output")
    p["raw_month_dir"] = str(Path(raw_root) / year / mon)
    p["raw_temp_month_dir"] = str(Path(raw_temp_root) / year / mon)
    return cfg
