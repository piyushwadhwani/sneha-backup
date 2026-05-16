"""Anonymization page — generate anonymized output files (non-production)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import streamlit as st

from src.ui.components.status import danger_banner, section_header, show_pipeline_result
from src.ui.services.pipeline_runner import PipelineRunner

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent


def render(config: dict[str, Any]) -> None:
    section_header(
        "Anonymization",
        "Generate anonymized copies of source files for non-production / debugging use.",
    )

    danger_banner(
        "<strong>NON-PRODUCTION ONLY.</strong> Anonymized files are written to "
        "<code>data/anonymized_raw_temp/</code> and must NEVER be mixed with production "
        "raw files. This menu is completely separate from the main pipeline."
    )

    month = config.get("month", "")
    yyyymm = month.replace("-", "") if month else ""
    paths = config.get("paths", {})
    runner = PipelineRunner()

    st.divider()

    # ------------------------------------------------------------------ #
    # Source selection
    # ------------------------------------------------------------------ #
    st.subheader("Source Directory")

    raw_temp_dir = paths.get("raw_temp_month_dir", "")
    raw_dir = paths.get("raw_month_dir", "")

    source_option = st.radio(
        "Select source",
        options=["raw_temp (downloaded)", "raw (promoted)", "custom path"],
        horizontal=True,
    )

    if source_option == "raw_temp (downloaded)":
        source_dir = raw_temp_dir
    elif source_option == "raw (promoted)":
        source_dir = raw_dir
    else:
        source_dir = st.text_input("Custom source path", value="")

    if source_dir:
        st.caption(f"Source: `{source_dir}`")
        exists = Path(source_dir).exists()
        if not exists:
            st.warning(f"Directory does not exist: `{source_dir}`")

    st.divider()

    # ------------------------------------------------------------------ #
    # Output info
    # ------------------------------------------------------------------ #
    output_dir = PROJECT_ROOT / "data" / "anonymized_raw_temp" / yyyymm
    st.subheader("Output")
    st.caption(f"Output will be written to: `{output_dir}`")

    existing_files = list(output_dir.glob("*")) if output_dir.exists() else []
    if existing_files:
        st.warning(f"{len(existing_files)} file(s) already exist in output directory.")
        overwrite = st.checkbox("Overwrite existing anonymized files", value=False)
    else:
        overwrite = False

    st.divider()

    # ------------------------------------------------------------------ #
    # Run anonymization
    # ------------------------------------------------------------------ #
    st.subheader("Run Anonymization")
    dry_run = st.checkbox("Dry run (no files written)", value=False)

    if not month:
        st.warning("No reporting month selected.")
        return

    if st.button("Run Anonymization", type="primary"):
        with st.spinner(f"Anonymizing files for {month}…"):
            result = runner.run_anonymization(
                month=month,
                source_dir=source_dir if source_dir else None,
                overwrite=overwrite,
                dry_run=dry_run,
            )
        show_pipeline_result(result)

    # ------------------------------------------------------------------ #
    # Existing anonymized output
    # ------------------------------------------------------------------ #
    if output_dir.exists() and existing_files:
        st.divider()
        st.subheader("Existing Anonymized Output")
        rows = []
        from datetime import datetime
        for f in sorted(existing_files):
            if f.is_file():
                stat = f.stat()
                mtime = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
                rows.append({"File": f.name, "Size (KB)": f"{stat.st_size/1024:.1f}", "Modified": mtime})
        if rows:
            st.dataframe(rows, use_container_width=True, hide_index=True)
