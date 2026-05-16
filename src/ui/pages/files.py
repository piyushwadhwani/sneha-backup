"""Files / Promote page — manage raw_temp → raw promotion."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import streamlit as st

from src.ui.components.status import section_header, show_pipeline_result, warning_banner
from src.ui.components.tables import show_file_status_table
from src.ui.services.file_service import read_promote_log, scan_raw, scan_raw_temp
from src.ui.services.pipeline_runner import PipelineRunner


def render(config: dict[str, Any]) -> None:
    section_header(
        "Files / Promote",
        "Verify raw source files and promote raw_temp → raw for the selected month.",
    )

    month = config.get("month", "")
    paths = config.get("paths", {})
    runner = PipelineRunner()

    # ------------------------------------------------------------------ #
    # raw_temp section
    # ------------------------------------------------------------------ #
    st.subheader("raw_temp (downloaded files)")
    raw_temp_dir = paths.get("raw_temp_month_dir", "")
    st.caption(f"Path: `{raw_temp_dir}`")

    raw_temp_files = scan_raw_temp(config)
    show_file_status_table(raw_temp_files)

    missing = [f for f in raw_temp_files if not f.exists]
    if missing:
        warning_banner(
            f"{len(missing)} file(s) missing from raw_temp. "
            "Run the Download step or place the files manually before promoting."
        )

    st.divider()

    # ------------------------------------------------------------------ #
    # raw section
    # ------------------------------------------------------------------ #
    st.subheader("raw (promoted files)")
    raw_dir = paths.get("raw_month_dir", "")
    st.caption(f"Path: `{raw_dir}`")

    raw_files = scan_raw(config)
    show_file_status_table(raw_files)

    promote_log = read_promote_log(config)
    if promote_log:
        pn = promote_log.get("promote_number", "?")
        pa = (promote_log.get("promoted_at") or "")[:19]
        st.success(f"Last promoted: #{pn} at {pa}")
    else:
        st.info("No promote log found for this month.")

    st.divider()

    # ------------------------------------------------------------------ #
    # Promote action
    # ------------------------------------------------------------------ #
    st.subheader("Promote raw_temp → raw")

    if not month:
        st.warning("No reporting month selected.")
        return

    raw_temp_present = sum(1 for f in raw_temp_files if f.exists)
    if raw_temp_present == 0:
        st.warning("No files found in raw_temp. Download files first.")
        return

    dry_run = st.checkbox("Dry run (preview only — no files copied)", value=False)

    if promote_log:
        warning_banner(
            "Files have already been promoted for this month. Promoting again will "
            "overwrite raw files. Check the diff carefully."
        )
        confirm = st.checkbox("I understand — overwrite existing raw files", value=False)
    else:
        confirm = True

    if st.button("Promote Now", type="primary", disabled=not confirm):
        with st.spinner(f"Promoting files for {month}…"):
            result = runner.run_promote(month, dry_run=dry_run)
        show_pipeline_result(result)
        if result.success and not dry_run:
            st.info("Next step: go to **Transform** to run the full pipeline.")
            st.rerun()
