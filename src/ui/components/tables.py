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


def show_misship_table(entries: list[Any], include_closed: bool = False) -> None:
    if not entries:
        st.info("No MisShip entries found.")
        return
    rows = []
    for e in entries:
        if not include_closed and e.status == "closed":
            continue
        rows.append({
            "Invoice #": e.invoice_number,
            "Domain": getattr(e, "domain", "") or "(any)",
            "Customer": e.customer,
            "Amount": currency(e.amount),
            "Original Month": e.original_inv_yyyymm,
            "Effective Month": e.effective_inv_yyyymm,
            "Status": e.status,
            "Reason": e.reason,
            "Notes": e.notes,
            "Updated": e.updated_at[:10] if e.updated_at else "",
            "row_id": e.row_id,
        })
    if not rows:
        st.info("No entries to display.")
        return
    display_cols = [c for c in rows[0] if c != "row_id"]
    display_rows = [{k: r[k] for k in display_cols} for r in rows]
    st.dataframe(display_rows, use_container_width=True, hide_index=True)
