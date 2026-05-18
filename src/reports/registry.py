"""
Report registry — decorator + lookup table.

Use :func:`register_report` to add a Report subclass to the global registry.
:class:`ReportRegistry` exposes lookups by id and category.

Registration triggers at import time of each module under
``src/reports/definitions/`` — see :mod:`src.reports.__init__` for the walk.
"""
from __future__ import annotations

import logging
from typing import Type

from src.reports.base import Category, Report

logger = logging.getLogger(__name__)


class ReportRegistry:
    """Global registry of every Report instance.

    Backed by an ordered dict keyed by ``report.id`` so list order is
    insertion order, which is useful for stable UI rendering.
    """

    def __init__(self) -> None:
        self._reports: dict[str, Report] = {}

    def add(self, report: Report) -> None:
        if not report.id:
            raise ValueError(f"report {report!r} has no .id")
        if report.id in self._reports:
            raise ValueError(
                f"duplicate report id {report.id!r} — already registered "
                f"by {self._reports[report.id].__class__.__name__}"
            )
        self._reports[report.id] = report
        logger.debug("registered report %s (%s)", report.id, report.category)

    def get_all(self) -> list[Report]:
        return list(self._reports.values())

    def get_by_id(self, report_id: str) -> Report:
        if report_id not in self._reports:
            raise KeyError(f"unknown report id {report_id!r}")
        return self._reports[report_id]

    def get_by_category(self, category: Category) -> list[Report]:
        return [r for r in self._reports.values() if r.category == category]

    def categories(self) -> list[Category]:
        return sorted({r.category for r in self._reports.values()}, key=lambda c: c.value)

    def __len__(self) -> int:
        return len(self._reports)

    def __iter__(self):
        return iter(self._reports.values())


# Singleton — every @register_report adds to this instance.
registry = ReportRegistry()


def register_report(cls: Type[Report]) -> Type[Report]:
    """Class decorator.  Instantiates and registers the Report subclass."""
    if not isinstance(cls, type) or not issubclass(cls, Report):
        raise TypeError(
            f"@register_report expects a subclass of Report; got {cls!r}"
        )
    instance = cls()
    registry.add(instance)
    return cls
