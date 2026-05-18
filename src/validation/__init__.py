"""Validation framework + checks registry.

A check is a single SQL that returns the failing rows. The framework wraps it
to compute summary counts, fetch a preview slice for the UI, and export the
full failing set to xlsx. No new schemas; all queries are read-only.
"""
from src.validation.framework import (  # noqa: F401
    CheckResult,
    ValidationCheck,
    export_failing_rows,
    fetch_failing_rows,
    run_check,
)
from src.validation.checks import CHECKS  # noqa: F401
