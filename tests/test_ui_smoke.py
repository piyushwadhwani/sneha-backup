"""Smoke tests: verify all UI modules import without error."""
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def test_services_import():
    from src.ui.services import config_service, file_service, log_service, pipeline_runner, misship_service  # noqa: F401


def test_components_import():
    from src.ui.components import status, tables  # noqa: F401


def test_pages_import():
    from src.ui.pages import (  # noqa: F401
        dashboard,
        configuration,
        downloads,
        files,
        transform,
        validation,
        misship,
        excel_refresh,
        anonymization,
        logs,
        advanced,
    )


def test_pipeline_runner_dataclass():
    from src.ui.services.pipeline_runner import PipelineResult
    from datetime import datetime
    r = PipelineResult(
        step_name="test",
        success=True,
        started_at=datetime.now(),
        ended_at=datetime.now(),
        elapsed_seconds=1.0,
        stdout="hello",
        stderr="",
    )
    assert r.combined_output == "hello"
    assert r.success is True


def test_pipeline_runner_dry_run():
    from src.ui.services.pipeline_runner import PipelineRunner
    runner = PipelineRunner()
    result = runner.run_promote("2025-01", dry_run=True)
    assert result.success is True
    assert "DRY RUN" in result.stdout


def test_config_service_project_root():
    from src.ui.services.config_service import get_project_root
    root = get_project_root()
    assert root.is_dir()
    assert (root / "src").is_dir()


def test_file_service_scan_empty(tmp_path):
    from src.ui.services.file_service import scan_directory
    results = scan_directory(str(tmp_path), ["revenue.xlsx", "backlog.xlsx"])
    assert len(results) == 2
    assert all(not r.exists for r in results)


def test_log_service_list(tmp_path):
    from src.ui.services.log_service import list_log_files
    # Should return empty list for empty dir
    result = list_log_files(str(tmp_path))
    assert result == []


def test_log_service_read_tail(tmp_path):
    from src.ui.services.log_service import read_log_tail
    log = tmp_path / "test.log"
    log.write_text("line1\nline2\nline3\n", encoding="utf-8")
    tail = read_log_tail(str(log), n_lines=2)
    assert "line2" in tail
    assert "line3" in tail
