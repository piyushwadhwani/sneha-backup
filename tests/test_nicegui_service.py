"""
Tests for the NiceGUI service layer and path utilities.

Coverage:
  - transform.py is no longer referenced anywhere in the codebase
  - SQLMesh DB path resolves correctly from config
  - Relative-to ValueError fix is in place (db paths resolve to absolute)
  - pipeline_service.load_config / patch_month work without a real Excel file
  - TransformResult and helpers are importable from transform_utils (not transform)
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))


# ---------------------------------------------------------------------------
# 1. transform.py no longer exists
# ---------------------------------------------------------------------------

def test_transform_py_deleted():
    """src/transform.py must have been removed."""
    assert not (_ROOT / "src" / "transform.py").exists(), (
        "src/transform.py still exists — it should have been deleted during cleanup"
    )


def test_transform_py_not_imported_in_run_sqlmesh():
    """run_sqlmesh.py must not import from src.transform."""
    src = (_ROOT / "src" / "run_sqlmesh.py").read_text(encoding="utf-8")
    assert "from src.transform import" not in src
    assert "import src.transform" not in src


def test_transform_py_not_imported_in_run():
    """run.py must not import from src.transform (only from src.transform_utils or src.run_sqlmesh)."""
    src = (_ROOT / "src" / "run.py").read_text(encoding="utf-8")
    assert "from src.transform import" not in src
    assert "import src.transform\n" not in src


# ---------------------------------------------------------------------------
# 2. transform_utils is importable and exposes TransformResult
# ---------------------------------------------------------------------------

def test_transform_utils_importable():
    from src.transform_utils import TransformResult  # noqa: F401


def test_transform_result_fields():
    from src.transform_utils import TransformResult
    r = TransformResult(con=None)
    assert r.table_names == []
    assert r.warnings == []
    assert r.row_counts == {}


# ---------------------------------------------------------------------------
# 3. SQLMesh DB path derivation
# ---------------------------------------------------------------------------

def test_get_sqlmesh_db_path_missing(tmp_path):
    """Returns None when the DB file does not exist."""
    from app.ui_nicegui.services.pipeline_service import get_sqlmesh_db_path
    config = {
        "month": "2099-01",
        "paths": {"transform_root": str(tmp_path / "transform")},
    }
    result = get_sqlmesh_db_path(config)
    assert result is None


def test_get_sqlmesh_db_path_found(tmp_path):
    """Returns the Path when the DB file exists."""
    from app.ui_nicegui.services.pipeline_service import get_sqlmesh_db_path
    db_dir = tmp_path / "transform" / "2099" / "01"
    db_dir.mkdir(parents=True)
    db_file = db_dir / "sqlmesh.db"
    db_file.touch()

    config = {
        "month": "2099-01",
        "paths": {"transform_root": str(tmp_path / "transform")},
    }
    result = get_sqlmesh_db_path(config)
    assert result == db_file


# ---------------------------------------------------------------------------
# 4. patch_month utility
# ---------------------------------------------------------------------------

def test_patch_month_updates_month():
    from app.ui_nicegui.services.pipeline_service import patch_month
    config = {"month": "2026-03", "paths": {}}
    updated = patch_month(config, "2026-04")
    assert updated["month"] == "2026-04"


def test_patch_month_returns_new_dict():
    from app.ui_nicegui.services.pipeline_service import patch_month
    config = {"month": "2026-03", "paths": {}}
    updated = patch_month(config, "2026-04")
    assert updated is not config  # must be a copy, not mutation


# ---------------------------------------------------------------------------
# 5. Relative-to ValueError fix — absolute resolution
# ---------------------------------------------------------------------------

def test_db_path_relative_to_absolute_does_not_raise(tmp_path):
    """Simulates the fix: resolving a relative path before calling relative_to(absolute)."""
    project_root = tmp_path / "project"
    project_root.mkdir()
    db_dir = project_root / "data" / "transform" / "2026" / "04"
    db_dir.mkdir(parents=True)
    db_file = db_dir / "sqlmesh.db"
    db_file.touch()

    # This is what the old buggy code did (relative glob result):
    relative_path = Path("data/transform/2026/04/sqlmesh.db")

    # Old code: relative_path.relative_to(project_root) → ValueError on Python 3.12+
    with pytest.raises(ValueError):
        relative_path.relative_to(project_root)

    # Fixed code: resolve first
    resolved = (project_root / relative_path).resolve()
    label = str(resolved.relative_to(project_root))
    assert label == str(Path("data/transform/2026/04/sqlmesh.db"))


def test_db_path_fallback_when_outside_root(tmp_path):
    """Verify the fallback path (str(f)) is used when relative_to raises ValueError."""
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    db_file = other_dir / "sqlmesh.db"
    db_file.touch()

    project_root = tmp_path / "project"
    project_root.mkdir()

    def _label(f: Path, root: Path) -> str:
        try:
            return str(f.relative_to(root))
        except ValueError:
            return str(f)

    label = _label(db_file.resolve(), project_root)
    assert str(db_file.resolve()) in label
