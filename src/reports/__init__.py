"""
Report framework — single source of truth for every registered report.

Importing this package walks ``src/reports/definitions/`` and imports every
``.py`` module, which triggers the ``@register_report`` decorators and
populates the singleton :data:`registry`.

Public API:
  * :data:`registry`           — :class:`ReportRegistry` singleton.
  * :func:`refresh_one`        — run/refresh a single report.
  * :func:`refresh_all`        — refresh every registered report for a period.
  * :func:`get_categories`     — list of distinct :class:`Category` values.

Phase 12.
"""
from __future__ import annotations

import importlib
import logging
import pkgutil

from src.reports.base import Category, ExcelCol, ExcelSchema, Report, ReportParam
from src.reports.registry import register_report, registry
from src.reports.runner import RefreshResult, refresh_all, refresh_one

logger = logging.getLogger(__name__)


def _autoload_definitions() -> None:
    """Walk every module under ``src.reports.definitions`` so decorators fire.

    Failures import-time are logged but do not abort — that way a bad new
    report definition can't break the rest of the framework.
    """
    try:
        import src.reports.definitions as defs_pkg
    except Exception as exc:
        logger.warning("could not import src.reports.definitions: %s", exc)
        return

    for module_info in pkgutil.walk_packages(defs_pkg.__path__,
                                             prefix=defs_pkg.__name__ + "."):
        try:
            importlib.import_module(module_info.name)
        except Exception as exc:
            logger.warning("failed to import %s: %s", module_info.name, exc)


_autoload_definitions()


def get_categories() -> list[Category]:
    return registry.categories()


__all__ = [
    "Category",
    "ExcelCol",
    "ExcelSchema",
    "RefreshResult",
    "Report",
    "ReportParam",
    "get_categories",
    "refresh_all",
    "refresh_one",
    "register_report",
    "registry",
]
