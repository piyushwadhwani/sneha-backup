"""Downloads page — trigger QAD/source downloads for the selected month."""
from __future__ import annotations

from typing import Any

import streamlit as st

from src.ui.components.status import section_header, show_pipeline_result, warning_banner
from src.ui.services.pipeline_runner import PipelineRunner


def render(config: dict[str, Any]) -> None:
    section_header("QAD Downloads", "Fetch raw data files from configured sources.")

    month = config.get("month", "")
    sources = config.get("download_sources", {})
    runner = PipelineRunner()

    # ------------------------------------------------------------------ #
    # Source status table
    # ------------------------------------------------------------------ #
    st.subheader("Configured Sources")
    if not sources:
        st.info("No download sources configured in settings.xlsx.")
    else:
        rows = []
        for key, val in sources.items():
            rows.append({
                "Key": key,
                "Enabled": "✅" if val.get("enabled") else "❌",
                "Source Type": val.get("source_type", "—"),
                "Dest Filename": val.get("dest_filename", "—"),
                "Report Type": (val.get("options") or {}).get("report_type", "—"),
            })
        st.dataframe(rows, use_container_width=True, hide_index=True)

    st.divider()

    # ------------------------------------------------------------------ #
    # Download controls
    # ------------------------------------------------------------------ #
    st.subheader("Run Download")

    enabled_keys = [k for k, v in sources.items() if v.get("enabled")]
    all_keys = list(sources.keys())

    col1, col2 = st.columns([2, 1])
    with col1:
        selected = st.multiselect(
            "Select sources to download (leave blank = all enabled)",
            options=all_keys,
            default=[],
            help="Leave blank to download all enabled sources.",
        )
    with col2:
        dry_run = st.checkbox("Dry run (no files downloaded)", value=False)
        headless = st.checkbox("Headless browser", value=True,
                               help="Run Playwright browser without visible window.")
        timeout_mins = st.number_input(
            "Timeout (minutes)",
            min_value=5,
            max_value=60,
            value=20,
            step=5,
            help="How long to wait before giving up on a download. Increase for slow QAD connections.",
        )

    if not month:
        st.warning("No reporting month selected. Set one in the sidebar.")
        return

    warning_banner(
        "Downloads will open a browser session to QAD. Make sure your QAD credentials "
        "and browser profile are configured before running."
    )

    if st.button("Start Download", type="primary", disabled=not month):
        jobs = selected if selected else None
        with st.spinner(f"Downloading for {month}… (this may take several minutes)"):
            result = runner.run_downloads(month, selected_jobs=jobs, dry_run=dry_run, timeout=int(timeout_mins * 60))
        show_pipeline_result(result)

        if result.success:
            st.info("Next step: go to **Files / Promote** to promote raw_temp → raw.")

    st.divider()

    # ------------------------------------------------------------------ #
    # raw_temp status
    # ------------------------------------------------------------------ #
    st.subheader("raw_temp Status")
    from src.ui.services.file_service import scan_raw_temp
    from src.ui.components.tables import show_file_status_table
    files = scan_raw_temp(config)
    show_file_status_table(files)

    raw_temp_dir = config.get("paths", {}).get("raw_temp_month_dir", "")
    if raw_temp_dir:
        st.caption(f"Directory: `{raw_temp_dir}`")
