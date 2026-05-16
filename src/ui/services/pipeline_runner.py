"""
Pipeline runner service.

All pipeline steps are executed via subprocess against the existing CLI
(src/run.py) so that:
  - Playwright/DuckDB/SQLMesh run in their own process
  - stdout/stderr is captured cleanly for display in the UI
  - No risk of interfering with Streamlit's event loop
"""
from __future__ import annotations

import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
_RUN_PY = str(PROJECT_ROOT / "src" / "run.py")
_PYTHON = sys.executable


@dataclass
class PipelineResult:
    step_name: str
    success: bool
    started_at: datetime
    ended_at: datetime
    elapsed_seconds: float
    stdout: str = ""
    stderr: str = ""
    output_paths: list[Path] = field(default_factory=list)
    error_message: str | None = None

    @property
    def combined_output(self) -> str:
        parts = []
        if self.stdout:
            parts.append(self.stdout)
        if self.stderr:
            parts.append("--- stderr ---\n" + self.stderr)
        return "\n".join(parts).strip()


def _run_cli(args: list[str], timeout: int = 600) -> PipelineResult:
    """Run src/run.py with the given args and return a PipelineResult."""
    step_name = args[0] if args else "unknown"
    started = datetime.now()
    t0 = time.time()
    try:
        proc = subprocess.run(
            [_PYTHON, _RUN_PY] + args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(PROJECT_ROOT),
            timeout=timeout,
        )
        elapsed = time.time() - t0
        ended = datetime.now()
        success = proc.returncode == 0
        return PipelineResult(
            step_name=step_name,
            success=success,
            started_at=started,
            ended_at=ended,
            elapsed_seconds=round(elapsed, 1),
            stdout=proc.stdout or "",
            stderr=proc.stderr or "",
            error_message=None if success else f"Exit code {proc.returncode}",
        )
    except subprocess.TimeoutExpired:
        elapsed = time.time() - t0
        return PipelineResult(
            step_name=step_name,
            success=False,
            started_at=started,
            ended_at=datetime.now(),
            elapsed_seconds=round(elapsed, 1),
            error_message=f"Timed out after {timeout}s",
        )
    except Exception as exc:
        elapsed = time.time() - t0
        return PipelineResult(
            step_name=step_name,
            success=False,
            started_at=started,
            ended_at=datetime.now(),
            elapsed_seconds=round(elapsed, 1),
            error_message=str(exc),
        )


class PipelineRunner:
    def run_downloads(
        self,
        month: str,
        selected_jobs: list[str] | None = None,
        dry_run: bool = False,
        timeout: int = 1200,
    ) -> PipelineResult:
        if dry_run:
            return _dry_run_result("download")
        args = ["download", "--month", month]
        if selected_jobs:
            for job in selected_jobs:
                args += ["--file", job]
        return _run_cli(args, timeout=timeout)

    def run_promote(self, month: str, dry_run: bool = False) -> PipelineResult:
        if dry_run:
            return _dry_run_result("promote")
        return _run_cli(["promote", "--month", month, "--force"], timeout=120)

    def run_pipeline(
        self,
        month: str,
        skip_snapshot: bool = False,
        overwrite: bool = False,
        dry_run: bool = False,
    ) -> PipelineResult:
        if dry_run:
            return _dry_run_result("run")
        args = ["run", "--month", month]
        if skip_snapshot:
            args.append("--skip-snapshot")
        if overwrite:
            args.append("--overwrite")
        return _run_cli(args, timeout=900)

    def run_transform(self, month: str, dry_run: bool = False) -> PipelineResult:
        """Run pipeline without the snapshot/validate/report steps via rerun."""
        if dry_run:
            return _dry_run_result("rerun")
        return _run_cli(["rerun", "--month", month], timeout=900)

    def run_validation(self, month: str) -> PipelineResult:
        return _run_cli(["validate", "--month", month], timeout=120)

    def run_snapshot(self, month: str, overwrite: bool = False) -> PipelineResult:
        args = ["snapshot", "--month", month]
        if overwrite:
            args.append("--overwrite")
        return _run_cli(args, timeout=120)

    def run_finalize(self, month: str, dry_run: bool = False) -> PipelineResult:
        if dry_run:
            return _dry_run_result("finalize")
        # --force: UI handles confirmation; without it the subprocess blocks on input()
        return _run_cli(["finalize", "--month", month, "--force"], timeout=120)

    def run_clear_finalize(self, month: str, dry_run: bool = False) -> PipelineResult:
        if dry_run:
            return _dry_run_result("unfinalize")
        # --yes: UI handles confirmation
        return _run_cli(["unfinalize", "--month", month, "--yes"], timeout=60)

    def run_excel_refresh(
        self,
        month: str,
        selected_reports: list[str] | None = None,
        dry_run: bool = False,
        run_version: int | None = None,
        refresh_db: bool = True,
        timeout: int = 600,
    ) -> PipelineResult:
        """Run the standalone Excel report command.

        Builds reporting.db for *month* (unless refresh_db=False) and rewrites
        the xlsx output(s) under output/YYYY/MM/v{run_version}/.

        Parameters
        ----------
        selected_reports : list of report keys to generate. Choices:
            'financial', 'customer_con', 'curated_revenue'. None or empty
            falls back to ['financial'] (CLI default).
        """
        if dry_run:
            return _dry_run_result("report")
        args = ["report", "--month", month]
        if run_version is not None:
            args += ["--version", str(run_version)]
        if not refresh_db:
            args.append("--no-db-refresh")
        for key in selected_reports or []:
            args += ["--include", key]
        return _run_cli(args, timeout=timeout)

    def rebuild_reporting_db(
        self,
        month: str | None = None,
        dry_run: bool = False,
    ) -> PipelineResult:
        """Rebuild reporting.db. Pass month=None for a full rebuild."""
        if dry_run:
            return _dry_run_result("rebuild-db")
        args = ["rebuild-db"]
        if month:
            args += ["--month", month]
        return _run_cli(args, timeout=300)

    def run_anonymization(
        self,
        month: str,
        source_dir: str | None = None,
        overwrite: bool = False,
        dry_run: bool = False,
    ) -> PipelineResult:
        if dry_run:
            return _dry_run_result("anonymize")
        args = ["anonymize", "--month", month]
        if source_dir:
            args += ["--source", source_dir]
        if overwrite:
            args.append("--overwrite")
        return _run_cli(args, timeout=300)

    def validate_config(self, settings_path: str = "config/settings.xlsx") -> PipelineResult:
        return _run_cli(["config", "validate", "--file", settings_path], timeout=30)

    def show_config(self, settings_path: str = "config/settings.xlsx") -> PipelineResult:
        return _run_cli(["config", "show", "--file", settings_path], timeout=30)


def _dry_run_result(step: str) -> PipelineResult:
    return PipelineResult(
        step_name=step,
        success=True,
        started_at=datetime.now(),
        ended_at=datetime.now(),
        elapsed_seconds=0.0,
        stdout=f"[DRY RUN] Would execute: {step}. No files were modified.",
    )
