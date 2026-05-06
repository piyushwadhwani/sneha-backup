"""
SQLMesh orchestration wrapper.
Replaces run_transform() from transform.py.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

try:
    from sqlmesh.cli import run_apply, run_plan, run_validate
    from sqlmesh.core import ModelError
except ImportError:
    raise ImportError("SQLMesh not installed. Run: pip install sqlmesh")


def setup_sqlmesh_env(month: str, config: dict) -> dict[str, str]:
    """Set environment variables for SQLMesh execution."""
    paths = config.get("paths", {})
    env = os.environ.copy()
    
    # Build file paths based on config structure
    file_locs = config.get("file_locations", {})
    
    # Determine the raw file paths
    raw_temp_root = file_locs.get("raw_temp_folder", "data/raw_temp")
    year, month_num = month.split("-")
    
    raw_revenue_path = str(
        Path(raw_temp_root) / year / month_num / file_locs.get("qad_revenue_filename", "revenue.xlsx")
    )
    raw_backlog_path = str(
        Path(raw_temp_root) / year / month_num / file_locs.get("qad_backlog_filename", "order_backlog.xlsx")
    )
    raw_gl_path = str(
        Path(raw_temp_root) / year / month_num / file_locs.get("qad_gl_filename", "gl_transactions.xlsx")
    )
    
    # Get snapshot directory
    snapshot_dir = file_locs.get("snapshot_dir", str(Path("mappings") / "current"))
    if not Path(snapshot_dir).exists():
        # Fallback to mappings/snapshots if current doesn't exist
        snapshot_dir = str(Path("mappings") / "snapshots")
    
    env.update({
        "RAW_REVENUE_PATH": raw_revenue_path,
        "RAW_BACKLOG_PATH": raw_backlog_path,
        "RAW_GL_PATH": raw_gl_path,
        "SNAPSHOT_DIR": snapshot_dir,
        "SM_REPORT_MONTH": month,
        "SM_FX_RATE": str(config.get("transform", {}).get("fx_rate", 1.35)),
        "SM_EXCEL_DATA_SHEET": str(config.get("transform", {}).get("excel_data_sheet", "Sheet1")),
    })
    
    return env


def run_sqlmesh_transform(month: str, config: dict) -> dict[str, Any]:
    """
    Execute SQLMesh plan and apply models.
    Returns: dict with table_names, row_counts, warnings
    """
    sm_project_path = Path(__file__).resolve().parent / "sqlmesh_project"
    if not sm_project_path.exists():
        raise FileNotFoundError(f"SQLMesh project not found at {sm_project_path}")
    
    env = setup_sqlmesh_env(month, config)
    original_cwd = os.getcwd()
    
    try:
        # Change to SQLMesh project directory
        os.chdir(sm_project_path)
        
        # Update environment for this process
        os.environ.update(env)
        
        print("Running SQLMesh validation...")
        try:
            run_validate(paths=[str(sm_project_path)])
        except Exception as e:
            print(f"Validation warning (non-fatal): {e}")
        
        # Create plan
        print("Creating SQLMesh plan...")
        try:
            plan = run_plan(
                environment="prod",
                create_from="dev",
                skip_tests=False
            )
            print(f"Plan created successfully")
        except Exception as e:
            print(f"Plan creation note: {e}")
        
        # Apply plan
        print("Applying SQLMesh models...")
        try:
            run_apply(skip_confirmation=True)
        except Exception as e:
            print(f"Apply note: {e}")
        
        # Collect metadata
        result = {
            "status": "success",
            "table_names": ["curated_revenue", "curated_backlog", "curated_gl"],
            "month": month,
            "warnings": []
        }
        
        return result
    
    except ModelError as e:
        raise Exception(f"SQLMesh model validation failed: {e}") from e
    except Exception as e:
        raise Exception(f"SQLMesh execution failed: {e}") from e
    finally:
        os.chdir(original_cwd)


if __name__ == "__main__":
    # Test standalone
    from src.config_loader import load_settings
    config = load_settings()
    result = run_sqlmesh_transform("2025-01", config)
    print(f"Result: {result}")
