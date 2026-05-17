"""Table / dataframe display helpers for the UI."""
from __future__ import annotations

from typing import Any

import streamlit as st


def show_file_status_table(file_statuses: list[Any]) -> None:
    """Render a file status list as a styled Streamlit table."""
    if not file_statuses:
        st.info("No files configured.")
        return
    rows = []
    for f in file_statuses:
        rows.append({
            "File": f.name,
            "Exists": "✅" if f.exists else "❌",
            "Size (KB)": f"{f.size_kb:,.1f}" if f.exists else "—",
            "Modified": f.modified if f.exists else "—",
            "Path": f.path,
        })
    st.dataframe(rows, use_container_width=True, hide_index=True)


def show_run_history_table(versions: list[dict]) -> None:
    if not versions:
        st.info("No run history for this month.")
        return
    rows = []
    for v in versions:
        rows.append({
            "Version": v.get("version", ""),
            "Run At": v.get("run_at", ""),
            "Revenue ($)": f"{v.get('revenue', 0):,.0f}",
            "YTD Revenue ($)": f"{v.get('ytd_revenue', 0):,.0f}",
            "Output Path": v.get("path", ""),
        })
    st.dataframe(rows, use_container_width=True, hide_index=True)


def show_validation_errors(errors: list[Any], label: str = "Errors") -> None:
    if not errors:
        st.success(f"No {label.lower()}.")
        return
    rows = [{"Level": getattr(e, "level", ""), "Check": getattr(e, "check_name", ""),
             "Message": getattr(e, "message", ""), "Detail": getattr(e, "detail", "")}
            for e in errors]
    st.dataframe(rows, use_container_width=True, hide_index=True)


def show_dict_as_table(data: dict, key_label: str = "Key", val_label: str = "Value") -> None:
    rows = [{key_label: k, val_label: str(v)} for k, v in data.items()]
    st.dataframe(rows, use_container_width=True, hide_index=True)


def currency(value: float) -> str:
    return f"${value:,.2f}"


