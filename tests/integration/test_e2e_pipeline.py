"""
Integration test — thin pytest wrapper around the E2E pipeline tool.

How to run
----------
Standard (data must exist in data/raw_temp/YYYY/MM/):
    RUN_E2E_PIPELINE_TEST=1 pytest tests/integration/test_e2e_pipeline.py -v

Specific flags:
    RUN_E2E_PIPELINE_TEST=1 pytest tests/integration/ -m integration -v
    RUN_E2E_PIPELINE_TEST=1 pytest tests/integration/ -m integration --log-cli-level=INFO

All integration tests are **skipped** by default unless the environment variable
``RUN_E2E_PIPELINE_TEST=1`` is set.  This prevents accidental slow runs during
routine unit-test passes.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Ensure project root is on sys.path (needed when pytest is invoked directly
# from tests/integration/ or a CI environment).
# ---------------------------------------------------------------------------
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

# ---------------------------------------------------------------------------
# Guard — skip unless explicitly enabled
# ---------------------------------------------------------------------------
_ENABLED = os.getenv("RUN_E2E_PIPELINE_TEST", "").strip() == "1"

pytestmark = pytest.mark.integration


@pytest.mark.skipif(not _ENABLED, reason="Set RUN_E2E_PIPELINE_TEST=1 to enable")
def test_e2e_pipeline_default() -> None:
    """
    Full pipeline smoke test, skipping the download step (default).

    Asserts that every non-skipped step passes when raw source data
    is already present in data/raw_temp/YYYY/MM/.
    """
    from tools.run_e2e_pipeline_test import main, parse_args

    exit_code = main(["--skip-download", "--keep-output", "--verbose"])

    assert exit_code == 0, (
        "E2E pipeline test returned a non-zero exit code. "
        "Check the console output above for which step failed."
    )


@pytest.mark.skipif(not _ENABLED, reason="Set RUN_E2E_PIPELINE_TEST=1 to enable")
def test_e2e_pipeline_dry_run() -> None:
    """
    Dry-run mode must complete without modifying any files and return exit code 0.

    This test can run without any raw data present because --dry-run
    bypasses all file operations.
    """
    from tools.run_e2e_pipeline_test import main

    exit_code = main(["--dry-run"])

    assert exit_code == 0, "Dry-run should always pass (no files touched)."
