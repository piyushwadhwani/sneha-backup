"""Configuration page — view and validate pipeline config."""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import streamlit as st

from src.ui.components.status import danger_banner, section_header, warning_banner
from src.ui.services.config_service import (
    PROJECT_ROOT,
    render_pipeline_config,
    validate_pipeline_config,
)


def render(config: dict[str, Any]) -> None:
    section_header("Configuration", "View and validate the pipeline configuration.")

    settings_path = "config/settings.xlsx"
    yaml_path = "config/settings.yaml"

    # ------------------------------------------------------------------ #
    # Active config summary
    # ------------------------------------------------------------------ #
    st.subheader("Active Configuration")

    meta_cols = st.columns(3)
    meta_cols[0].metric("Month", config.get("month", "—"))
    meta_cols[1].metric("Run Version", f"v{config.get('run_version', '?')}")
    meta_cols[2].metric("Company", config.get("company", "—"))

    # Transform parameters
    transform = config.get("transform", {})
    t_cols = st.columns(2)
    t_cols[0].metric("FX Rate", transform.get("fx_rate", "—"))
    t_cols[1].metric("Excel Data Sheet", transform.get("excel_data_sheet", "—"))

    st.divider()

    # ------------------------------------------------------------------ #
    # Validation
    # ------------------------------------------------------------------ #
    st.subheader("Config Validation")
    if st.button("Validate config now", type="primary"):
        with st.spinner("Validating…"):
            errors = validate_pipeline_config(settings_path)
        if not errors:
            st.success("Configuration is valid.")
        else:
            for err in errors:
                st.error(err)

    st.divider()

    # ------------------------------------------------------------------ #
    # Source file access
    # ------------------------------------------------------------------ #
    st.subheader("Config Files")
    cf_cols = st.columns(2)
    xlsx_abs = PROJECT_ROOT / settings_path
    yaml_abs = PROJECT_ROOT / yaml_path

    with cf_cols[0]:
        st.markdown(f"**Settings workbook** (`{settings_path}`)")
        st.caption(f"Full path: `{xlsx_abs}`")
        if st.button("Open settings.xlsx"):
            try:
                subprocess.Popen(["explorer", "/select,", str(xlsx_abs)])
            except OSError:
                st.info(f"Open manually: `{xlsx_abs}`")
        st.caption(
            "Edit reporting month, FX rate, download sources, and thresholds here. "
            "Reload the UI after saving."
        )

    with cf_cols[1]:
        st.markdown(f"**YAML mirror** (`{yaml_path}`)")
        st.caption(f"Full path: `{yaml_abs}`")
        st.caption("Auto-generated from settings.xlsx on each load. Read-only.")

    st.divider()

    # ------------------------------------------------------------------ #
    # Resolved config (advanced)
    # ------------------------------------------------------------------ #
    with st.expander("Advanced: Resolved Configuration (YAML)", expanded=False):
        warning_banner(
            "This shows all resolved paths and values as the pipeline sees them. "
            "Do not edit this directly — edit <code>config/settings.xlsx</code> instead.",
        )
        if st.button("Load resolved config"):
            with st.spinner("Loading…"):
                rendered = render_pipeline_config(settings_path)
            st.code(rendered, language="yaml")

    # ------------------------------------------------------------------ #
    # Paths reference
    # ------------------------------------------------------------------ #
    with st.expander("Path Reference", expanded=False):
        paths = config.get("paths", {})
        if paths:
            rows = [{"Path Key": k, "Value": v} for k, v in sorted(paths.items())]
            st.dataframe(rows, use_container_width=True, hide_index=True)
        else:
            st.info("No path config found.")

    # ------------------------------------------------------------------ #
    # Download sources
    # ------------------------------------------------------------------ #
    with st.expander("Download Sources", expanded=False):
        sources = config.get("download_sources", {})
        if sources:
            rows = []
            for key, val in sources.items():
                rows.append({
                    "Key": key,
                    "Enabled": "✅" if val.get("enabled") else "❌",
                    "Source Type": val.get("source_type", "—"),
                    "Dest Filename": val.get("dest_filename", "—"),
                })
            st.dataframe(rows, use_container_width=True, hide_index=True)
        else:
            st.info("No download sources configured.")
