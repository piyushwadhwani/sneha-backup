"""Page 8 — Logs / Diagnostics."""
from __future__ import annotations

import io
from datetime import datetime, timedelta
from pathlib import Path

import streamlit as st

from src import warehouse
from src.ui.components import (
    page_title,
    section_title,
)
from src.ui.services.page_helpers import (
    PROJECT_ROOT,
    list_periods,
    page_setup,
)


_RUN_TYPES = ["(all)", "load", "adjusted_rebuild", "finalize", "unfinalize"]
_STATUSES  = ["(all)", "running", "ok", "error"]


def _audit_rows(filters: dict) -> list[dict]:
    where: list[str] = ["1=1"]
    params: list = []
    if filters.get("period") and filters["period"] != "(all)":
        where.append("report_period = ?")
        params.append(filters["period"])
    if filters.get("run_type") and filters["run_type"] != "(all)":
        where.append("run_type = ?")
        params.append(filters["run_type"])
    if filters.get("date_from"):
        where.append("started_at >= ?")
        params.append(filters["date_from"])
    if filters.get("date_to"):
        where.append("started_at <= ?")
        params.append(filters["date_to"])

    sql = (
        "SELECT run_id, report_period, run_type, started_at, ended_at, "
        "       rows_deleted, rows_inserted, notes "
        "  FROM audit_run "
        " WHERE " + " AND ".join(where) +
        " ORDER BY started_at DESC LIMIT 500"
    )
    try:
        with warehouse.connect(read_only=True) as conn:
            rows = conn.execute(sql, params).fetchall()
    except Exception as exc:
        st.warning(f"Could not query audit_run: {exc}")
        return []

    out: list[dict] = []
    for r in rows:
        started, ended = r[3], r[4]
        status = "running" if ended is None else "ok"
        if r[7] and "error" in str(r[7]).lower():
            status = "error"
        out.append({
            "Run ID":       (r[0] or "")[:8],
            "Period":       r[1] or "",
            "Run Type":     r[2] or "",
            "Started At":   str(started)[:19] if started else "",
            "Completed At": str(ended)[:19] if ended else "",
            "Status":       status,
            "Deleted":      int(r[5] or 0),
            "Inserted":     int(r[6] or 0),
            "Notes":        (r[7] or "")[:120],
        })
    return out


def _render_filters(periods: list[str], key_prefix: str) -> dict:
    cols = st.columns([2, 2, 2, 2, 2, 1])
    with cols[0]:
        period = st.selectbox("Period", ["(all)"] + periods,
                              key=f"{key_prefix}_period")
    with cols[1]:
        run_type = st.selectbox("Run Type", _RUN_TYPES,
                                key=f"{key_prefix}_run_type")
    with cols[2]:
        status = st.selectbox("Status", _STATUSES, key=f"{key_prefix}_status")
    with cols[3]:
        d_from = st.date_input("From",
                               value=(datetime.now() - timedelta(days=30)).date(),
                               key=f"{key_prefix}_from")
    with cols[4]:
        d_to = st.date_input("To", value=datetime.now().date(),
                             key=f"{key_prefix}_to")
    with cols[5]:
        st.write("")
        st.button("Filter", use_container_width=True, key=f"{key_prefix}_btn")
    return {
        "period":    period,
        "run_type":  run_type,
        "status":    status,
        "date_from": datetime.combine(d_from, datetime.min.time()),
        "date_to":   datetime.combine(d_to,   datetime.max.time()),
    }


def _render_audit_table(rows: list[dict], key_prefix: str) -> None:
    if not rows:
        st.caption("No matching audit_run rows.")
        return
    df_event = st.dataframe(
        rows, use_container_width=True, hide_index=True,
        selection_mode="single-row", on_select="rerun",
        key=f"{key_prefix}_table",
    )
    try:
        sel = df_event.selection.rows  # type: ignore[attr-defined]
    except Exception:
        sel = []
    if sel:
        row = rows[sel[0]]
        with st.expander(f"Run {row['Run ID']} — detail", expanded=True):
            st.json(row)


def render() -> None:
    page_setup()

    left_col, action_col = section_title("8. Logs / Diagnostics", action=True)
    with action_col:
        if st.button("Export Logs", use_container_width=True, key="lg_export"):
            try:
                buf = io.StringIO()
                rows = _audit_rows({})
                if rows:
                    import csv
                    w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
                    w.writeheader()
                    w.writerows(rows)
                ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                st.download_button(
                    "Download audit_run.csv",
                    data=buf.getvalue().encode("utf-8"),
                    file_name=f"audit_run_{ts}.csv",
                    mime="text/csv",
                    key="lg_export_dl",
                )
            except Exception as exc:
                st.error(f"Export failed: {exc}")

    periods = [p["period"] for p in list_periods()]

    tab_run, tab_sys, tab_audit = st.tabs(
        ["Run Logs", "System Logs", "Audit Logs"]
    )

    with tab_run:
        section_title("Run Logs")
        filters = _render_filters(periods, "lg_run")
        rows = _audit_rows(filters)
        if filters.get("status") and filters["status"] != "(all)":
            rows = [r for r in rows if r["Status"] == filters["status"]]
        _render_audit_table(rows, "lg_run")

    with tab_sys:
        section_title("System Logs")
        log_path = PROJECT_ROOT / "logs" / "app.log"
        candidates = sorted((PROJECT_ROOT / "logs").glob("*.log"),
                            key=lambda p: p.stat().st_mtime, reverse=True) \
                     if (PROJECT_ROOT / "logs").exists() else []
        if not candidates:
            st.caption("No system logs yet.")
        else:
            picked = st.selectbox("Log file",
                                  [str(c.relative_to(PROJECT_ROOT)) for c in candidates],
                                  key="lg_sys_file")
            try:
                content = (PROJECT_ROOT / picked).read_text(
                    encoding="utf-8", errors="replace")
                st.code(content[-20000:], language="log")
            except Exception as exc:
                st.warning(f"Could not read {picked}: {exc}")

    with tab_audit:
        section_title("Audit Logs")
        filters = _render_filters(periods, "lg_audit")
        # Force run_type to audit-relevant subset
        rows = _audit_rows(filters)
        rows = [r for r in rows
                if r["Run Type"] in ("finalize", "unfinalize")]
        _render_audit_table(rows, "lg_audit")


render()
