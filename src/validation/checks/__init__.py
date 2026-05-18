"""Validation checks registry.

The registry is the only thing the UI imports — `validation.py` iterates over
`CHECKS` and renders them. To add a new check: define a `ValidationCheck`
in one of the topical modules and append it to that module's list.
"""
from src.validation.checks.mappings import CHECKS as _MAPPINGS_CHECKS
from src.validation.checks.misship import CHECKS as _MISSHIP_CHECKS
from src.validation.checks.revenue import CHECKS as _REVENUE_CHECKS

CHECKS = [
    *_MISSHIP_CHECKS,
    *_MAPPINGS_CHECKS,
    *_REVENUE_CHECKS,
]
