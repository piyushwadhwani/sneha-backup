"""Excel Report Refresh page."""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import streamlit as st

from src.ui.components.status import section_header, show_pipeline_result, warning_banner
from src.ui.services.pipeline_runner import PipelineRunner

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent


def render(config: dict[str, Any]) -> None:
    section_header(
        "Excel Report Refresh",
        "Generate and refresh Excel output workbooks for the selected month.",
    )

    month = config.get("month", "")
    paths = config.get("paths", {})
    runner = PipelineRunner()

    # ------------------------------------------------------------------ #
    # Current output workbook status
    # ------------------------------------------------------------------ #
    st.subheader("Output Workbooks")
    out_dir = paths.get("output_version_dir", "")
    if out_dir and Path(out_dir).exists():
        xlsx_files = list(Path(out_dir).glob("*.xlsx"))
        if xlsx_files:
            rows = []
            for f in xlsx_files:
                stat = f.stat()
                from datetime import datetime
                mtime = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
                rows.append({
                    "File": f.name,
                    "Size (KB)": f"{stat.st_size / 1024:.1f}",
                    "Modified": mtime,
                    "Path": str(f),
                })
            st.dataframe(rows, use_container_width=True, hide_index=True)

            c1, c2 = st.columns(2)
            if c1.button("Open output folder"):
                try:
                    subprocess.Popen(["explorer", str(Path(out_dir))])
                except OSError:
                    st.info(f"Open manually: `{out_dir}`")
        else:
            st.info(f"No .xlsx files found in `{out_dir}`.")
    else:
        st.info("No output directory found for this run version. Run the pipeline first.")

    st.divider()

    # ------------------------------------------------------------------ #
    # Report templates
    # ------------------------------------------------------------------ #
    templates_dir = PROJECT_ROOT / "templates"
    if templates_dir.exists():
        templates = list(templates_dir.glob("*.xlsx")) + list(templates_dir.glob("*.xlsm"))
        if templates:
            st.subheader("Report Templates")
            rows = [{"Template": f.name, "Path": str(f)} for f in templates]
            st.dataframe(rows, use_container_width=True, hide_index=True)

    st.divider()

    # ------------------------------------------------------------------ #
    # Refresh action
    # ------------------------------------------------------------------ #
    st.subheader("Refresh Excel Reports")

    warning_banner(
        "The Excel report is generated as part of the full pipeline run. "
        "A standalone refresh command is not yet available. "
        "Use <strong>Run Full Pipeline</strong> in the Transform page to regenerate reports."
    )

    st.info(
        "**TODO**: When a standalone `report` CLI command is added to `src/run.py`, "
        "this button will call it directly."
    )

    dry_run = st.checkbox("Dry run", value=True)
    if st.button("Refresh Reports", disabled=True):
        result = runner.run_excel_refresh(month, dry_run=dry_run)
        show_pipeline_result(result)
