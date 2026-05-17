"""Thin wrapper around src.config / src.config_loader for the UI layer.

The Phase 4 UI no longer needs a sidebar month picker — each page (Period
Operations, Dashboard, Export) selects a period in-page from
control_period. So this module only exposes the three calls the UI uses:

    load_pipeline_config()      → dict
    validate_pipeline_config()  → list[str]
    render_pipeline_config()    → str (YAML)

Plus the small `_project_cwd` / `get_project_root` helpers.
"""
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
    from src.config import load_config
    with _project_cwd():
        return load_config(settings_path).to_dict()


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
    from src.config import load_config, render_config
    with _project_cwd():
        try:
            cfg = load_config(settings_path)
            return render_config(cfg)
        except Exception as exc:
            return f"Error loading config: {exc}"
