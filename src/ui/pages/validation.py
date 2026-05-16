"""Validation page — run and display validation checks."""
from __future__ import annotations

from typing import Any

import streamlit as st

from src.ui.components.status import section_header, show_pipeline_result
from src.ui.components.tables import show_validation_errors
from src.ui.services.pipeline_runner import PipelineRunner


def render(config: dict[str, Any]) -> None:
    section_header(
        "Validation",
        "Run input validation checks for the selected month.",
    )

    month = config.get("month", "")
    runner = PipelineRunner()

    if not month:
        st.warning("No reporting month selected.")
        return

    # ------------------------------------------------------------------ #
    # Run validation
    # ------------------------------------------------------------------ #
    st.subheader("Run Validation")
    st.caption(
        "Validates raw input files: column presence, null checks, "
        "date ranges, row counts vs thresholds, and mapping coverage."
    )

    if st.button("Run Validation", type="primary"):
        with st.spinner(f"Validating {month}…"):
            result = runner.run_validation(month)
        show_pipeline_result(result)

        # Attempt to parse structured results from stdout
        if result.stdout:
            _parse_and_display_validation_output(result.stdout)

    st.divider()

    # ------------------------------------------------------------------ #
    # Last validation from manifest
    # ------------------------------------------------------------------ #
    st.subheader("Last Validation (from manifest)")
    from src.ui.services.file_service import read_last_manifest
    manifest = read_last_manifest(config)
    if not manifest:
        st.info("No run manifest found for this month.")
        return

    val_section = manifest.get("validation", {})
    if not val_section:
        st.info("No validation data in manifest.")
        return

    col1, col2, col3 = st.columns(3)
    col1.metric("Passed", "✅ Yes" if val_section.get("passed") else "❌ No")
    col2.metric("Errors", val_section.get("error_count", 0))
    col3.metric("Warnings", val_section.get("warning_count", 0))

    # Row counts
    row_counts = val_section.get("row_counts", {})
    if row_counts:
        st.subheader("Row Counts")
        rows = [{"Dataset": k, "Row Count": f"{v:,}"} for k, v in row_counts.items()]
        st.dataframe(rows, use_container_width=True, hide_index=True)


def _parse_and_display_validation_output(stdout: str) -> None:
    """Try to surface error/warning lines from CLI validation output."""
    lines = stdout.splitlines()
    errors = [l for l in lines if "ERROR" in l.upper() or "FAIL" in l.upper()]
    warnings = [l for l in lines if "WARN" in l.upper() or "WARNING" in l.upper()]
    if errors:
        st.subheader("Errors found")
        for e in errors:
            st.error(e.strip())
    if warnings:
        st.subheader("Warnings")
        for w in warnings:
            st.warning(w.strip())
