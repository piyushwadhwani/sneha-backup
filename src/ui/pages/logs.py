"""Logs / Diagnostics page."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import streamlit as st

from src.ui.components.status import section_header
from src.ui.services.log_service import list_log_files, read_log_full, read_log_tail

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent


def render(config: dict[str, Any]) -> None:
    section_header("Logs / Diagnostics", "Browse pipeline log files.")

    log_root = str(PROJECT_ROOT / "logs")

    # ------------------------------------------------------------------ #
    # Filters
    # ------------------------------------------------------------------ #
    col1, col2 = st.columns([2, 1])
    with col1:
        filter_month = st.text_input(
            "Filter by month (YYYY-MM)", value=config.get("month", ""), placeholder="2025-01"
        )
    with col2:
        n_tail = st.number_input("Lines to show (tail)", min_value=20, max_value=2000, value=100, step=50)

    # ------------------------------------------------------------------ #
    # Log file list
    # ------------------------------------------------------------------ #
    log_files = list_log_files(log_root, limit=100)

    if filter_month:
        log_files = [f for f in log_files if filter_month in f.month]

    if not log_files:
        st.info("No log files found." + (f" (filtered by: {filter_month})" if filter_month else ""))
        return

    st.caption(f"Found {len(log_files)} log file(s)")

    # Show table
    rows = [
        {
            "File": f.name,
            "Month": f.month,
            "Size (KB)": f"{f.size_bytes / 1024:.1f}",
            "Modified": f.modified,
        }
        for f in log_files
    ]
    st.dataframe(rows, use_container_width=True, hide_index=True)

    st.divider()

    # ------------------------------------------------------------------ #
    # Log viewer
    # ------------------------------------------------------------------ #
    st.subheader("Log Viewer")
    options = {f.name: f.path for f in log_files}
    selected_name = st.selectbox("Select log file", list(options.keys()))
    selected_path = options[selected_name]

    view_mode = st.radio("View mode", ["Tail (last N lines)", "Full file"], horizontal=True)

    if st.button("Load Log"):
        if view_mode == "Tail (last N lines)":
            content = read_log_tail(selected_path, n_lines=n_tail)
        else:
            content = read_log_full(selected_path)
        st.code(content, language=None)

        col1, col2 = st.columns(2)
        col1.caption(f"Path: `{selected_path}`")

    st.divider()

    # ------------------------------------------------------------------ #
    # Diagnostic info
    # ------------------------------------------------------------------ #
    with st.expander("Diagnostic Bundle", expanded=False):
        st.caption(
            "To collect a diagnostic bundle, zip the logs/ directory and share it. "
            "Log files are at:"
        )
        st.code(str(PROJECT_ROOT / "logs"), language=None)
        import subprocess
        if st.button("Open logs folder"):
            try:
                subprocess.Popen(["explorer", str(PROJECT_ROOT / "logs")])
            except OSError:
                st.info(f"Open manually: `{PROJECT_ROOT / 'logs'}`")
