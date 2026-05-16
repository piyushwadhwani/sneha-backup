"""
Pipeline service for the NiceGUI UI.

Thin wrapper around the existing src/ui/services/pipeline_runner.py so that
NiceGUI pages never call subprocess directly and never duplicate pipeline logic.

All heavy work (download, validate, transform, finalize) is delegated to the
existing CLI via src/run.py, exactly as the Streamlit UI does it.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Ensure project root is on sys.path before importing src.*
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from src.ui.services.pipeline_runner import PipelineResult, PipelineRunner, _run_cli  # noqa: E402
from src.ui.services.file_service import (  # noqa: E402
    FileStatus,
    get_output_files,
    list_output_versions,
    read_last_manifest,
    read_promote_log,
    scan_raw,
    scan_raw_temp,
)
from src.ui.services.log_service import LogFile, list_log_files, read_log_tail  # noqa: E402


@dataclass
class ValidationStatus:
    passed: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    raw_output: str = ""


@dataclass
class FolderStatus:
    name: str
    path: str
    exists: bool
    file_count: int = 0


def get_project_root() -> Path:
    return _PROJECT_ROOT


def load_config() -> dict[str, Any]:
    """Load pipeline config (same as Streamlit UI does)."""
    import os
    from contextlib import contextmanager

    @contextmanager
    def _cwd(p: Path):
        old = os.getcwd()
        try:
            os.chdir(str(p))
            yield
        finally:
            os.chdir(old)

    from src.config_loader import load_settings
    with _cwd(_PROJECT_ROOT):
        return load_settings()


def patch_month(config: dict[str, Any], month: str) -> dict[str, Any]:
    """Re-derive month-scoped paths without reloading the full config."""
    import copy
    cfg = copy.deepcopy(config)
    cfg["month"] = month
    year, mon = month.split("-")
    p = cfg["paths"]
    p["raw_month_dir"] = str(Path(p.get("raw_root", "data/raw")) / year / mon)
    p["raw_temp_month_dir"] = str(Path(p.get("raw_temp_root", "data/raw_temp")) / year / mon)
    p["snapshot_dir"] = str(Path("mappings") / "snapshots" / year / mon)
    return cfg


def get_folder_statuses(config: dict[str, Any]) -> list[FolderStatus]:
    paths = config.get("paths", {})
    year, mon = config.get("month", "0000-00").split("-")
    checked = [
        ("Raw temp",    paths.get("raw_temp_month_dir", "")),
        ("Raw",         paths.get("raw_month_dir", "")),
        ("Prepared",    str(Path("data") / "prepared" / year / mon)),
        ("Transform",   str(Path("data") / "transform" / year / mon)),
        ("Output",      paths.get("output_version_dir", "")),
        ("Mappings",    paths.get("mappings_current", "mappings/current")),
        ("Finalized",   paths.get("finalized_month_dir", "")),
    ]
    result: list[FolderStatus] = []
    for name, path_str in checked:
        if not path_str:
            result.append(FolderStatus(name=name, path="", exists=False))
            continue
        p = _PROJECT_ROOT / path_str if not Path(path_str).is_absolute() else Path(path_str)
        exists = p.exists()
        count = sum(1 for _ in p.iterdir() if _.is_file()) if exists else 0
        result.append(FolderStatus(name=name, path=str(p), exists=exists, file_count=count))
    return result


def get_sqlmesh_db_path(config: dict[str, Any]) -> Path | None:
    year, mon = config["month"].split("-")
    transform_root_str = config.get("paths", {}).get("transform_root", "")
    if transform_root_str:
        transform_root = Path(transform_root_str) if Path(transform_root_str).is_absolute() else _PROJECT_ROOT / transform_root_str
    else:
        transform_root = _PROJECT_ROOT / "data" / "transform"
    db = transform_root / year / mon / "sqlmesh.db"
    return db if db.exists() else None


class PipelineService:
    """Facade that the NiceGUI pages call. Delegates to PipelineRunner."""

    def __init__(self) -> None:
        self._runner = PipelineRunner()

    def run_downloads(
        self,
        month: str,
        selected_jobs: list[str] | None = None,
    ) -> PipelineResult:
        return self._runner.run_downloads(month, selected_jobs=selected_jobs)

    def run_promote(self, month: str) -> PipelineResult:
        return self._runner.run_promote(month)

    def run_pipeline(self, month: str, skip_snapshot: bool = False, overwrite: bool = False) -> PipelineResult:
        return self._runner.run_pipeline(month, skip_snapshot=skip_snapshot, overwrite=overwrite)

    def run_transform(self, month: str) -> PipelineResult:
        return self._runner.run_transform(month)

    def run_validation(self, month: str) -> PipelineResult:
        return self._runner.run_validation(month)

    def run_snapshot(self, month: str, overwrite: bool = False) -> PipelineResult:
        return self._runner.run_snapshot(month, overwrite=overwrite)

    def run_finalize(self, month: str) -> PipelineResult:
        return self._runner.run_finalize(month)

    def validate_config(self) -> PipelineResult:
        return self._runner.validate_config()

    def get_raw_temp_files(self, config: dict[str, Any]) -> list[FileStatus]:
        return scan_raw_temp(config)

    def get_raw_files(self, config: dict[str, Any]) -> list[FileStatus]:
        return scan_raw(config)

    def get_output_files(self, config: dict[str, Any]) -> list[FileStatus]:
        return get_output_files(config)

    def get_run_history(self, config: dict[str, Any]) -> list[dict]:
        return list_output_versions(config)

    def get_last_manifest(self, config: dict[str, Any]) -> dict | None:
        return read_last_manifest(config)

    def get_promote_log(self, config: dict[str, Any]) -> dict | None:
        return read_promote_log(config)

    def list_logs(self, limit: int = 50) -> list[LogFile]:
        log_root = _PROJECT_ROOT / "logs"
        return list_log_files(str(log_root), limit=limit)

    def read_log(self, log_path: str, n_lines: int = 200) -> str:
        return read_log_tail(log_path, n_lines=n_lines)
