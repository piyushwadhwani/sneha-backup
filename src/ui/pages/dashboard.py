"""Dashboard page — pipeline status overview for the selected month."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import streamlit as st

from src.ui.components.status import section_header, step_card, warning_banner
from src.ui.components.tables import show_run_history_table
from src.ui.services.file_service import (
    list_output_versions,
    read_last_manifest,
    read_promote_log,
    scan_raw,
    scan_raw_temp,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent


def render(config: dict[str, Any]) -> None:
    section_header(
        "Dashboard",
        f"Reporting Automation — {config.get('company', '')}  |  Month: {config.get('month', '—')}",
    )

    month = config.get("month", "")
    paths = config.get("paths", {})

    # ------------------------------------------------------------------ #
    # Info bar
    # ------------------------------------------------------------------ #
    col1, col2, col3 = st.columns(3)
    col1.metric("Reporting Month", month or "—")
    col2.metric("Run Version", f"v{config.get('run_version', '?')}")
    col3.metric("Company", config.get("company", "—"))

    st.divider()

    # ------------------------------------------------------------------ #
    # Pipeline step status cards
    # ------------------------------------------------------------------ #
    st.subheader("Pipeline Status")

    raw_temp_files = scan_raw_temp(config)
    raw_files = scan_raw(config)
    promote_log = read_promote_log(config)
    last_manifest = read_last_manifest(config)

    raw_temp_present = sum(1 for f in raw_temp_files if f.exists)
    raw_temp_total = len(raw_temp_files)
    raw_present = sum(1 for f in raw_files if f.exists)
    raw_total = len(raw_files)

    cols = st.columns(5)

    # 1. Download
    if raw_temp_present == 0:
        dl_status, dl_detail = "pending", "No files in raw_temp"
    elif raw_temp_present < raw_temp_total:
        dl_status = "warn"
        dl_detail = f"{raw_temp_present}/{raw_temp_total} files"
    else:
        dl_status, dl_detail = "done", f"{raw_temp_present}/{raw_temp_total} files"
    step_card(cols[0], "1. Download", dl_status, dl_detail)

    # 2. Promote
    if promote_log:
        prom_detail = f"#{promote_log.get('promote_number','?')} at {(promote_log.get('promoted_at',''))[:16]}"
        prom_status = "done"
    elif raw_present > 0:
        prom_status, prom_detail = "done", f"{raw_present} file(s) in raw"
    else:
        prom_status, prom_detail = "pending", "Not promoted yet"
    step_card(cols[1], "2. Promote", prom_status, prom_detail)

    # 3. Transform
    if last_manifest:
        rev = last_manifest.get("control_totals", {}).get("month_revenue", 0)
        tf_status = "done"
        tf_detail = f"Revenue ${rev:,.0f}"
    else:
        tf_status, tf_detail = "pending", "No transform run yet"
    step_card(cols[2], "3. Transform", tf_status, tf_detail)

    # 4. Validate
    if last_manifest:
        val_errors = last_manifest.get("validation", {}).get("error_count", 0)
        val_status = "done" if val_errors == 0 else "warn"
        val_detail = "Passed" if val_errors == 0 else f"{val_errors} error(s)"
    else:
        val_status, val_detail = "pending", "Not validated"
    step_card(cols[3], "4. Validate", val_status, val_detail)

    # 5. Report
    if last_manifest:
        report_path = last_manifest.get("report_path", "")
        rp_status = "done" if report_path and Path(report_path).exists() else "warn"
        rp_detail = Path(report_path).name if report_path else "Path missing"
    else:
        rp_status, rp_detail = "pending", "No report yet"
    step_card(cols[4], "5. Report", rp_status, rp_detail)

    st.divider()

    # ------------------------------------------------------------------ #
    # Run history
    # ------------------------------------------------------------------ #
    st.subheader("Run History")
    versions = list_output_versions(config)
    show_run_history_table(versions)

    # ------------------------------------------------------------------ #
    # Output files
    # ------------------------------------------------------------------ #
    if last_manifest:
        st.subheader("Latest Output")
        report_path = last_manifest.get("report_path", "")
        manifest_path = last_manifest.get("manifest_path", report_path)
        if report_path:
            c1, c2 = st.columns(2)
            c1.text_input("Report file", value=report_path, disabled=True)
            if c2.button("Open output folder"):
                out_dir = str(Path(report_path).parent)
                try:
                    subprocess.Popen(["explorer", out_dir])
                except OSError:
                    st.warning(f"Could not open: {out_dir}")

    # ------------------------------------------------------------------ #
    # YTD finalization status
    # ------------------------------------------------------------------ #
    st.subheader("YTD Finalization")
    _show_finalization_status(config)

    # ------------------------------------------------------------------ #
    # Recent log
    # ------------------------------------------------------------------ #
    log_path = paths.get("log_path", "")
    if log_path and Path(log_path).is_file():
        with st.expander("Recent Log (last 50 lines)"):
            from src.ui.services.log_service import read_log_tail
            st.code(read_log_tail(log_path, 50), language=None)


def _show_finalization_status(config: dict[str, Any]) -> None:
    """Show a month-by-month finalization badge row plus reporting DB status."""
    import sys
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from src.ui.components.status import badge
    from src.ui.services.config_service import _project_cwd, get_project_root

    try:
        from src.utils import list_finalized_months
        with _project_cwd():
            finalized = set(list_finalized_months(config))
    except Exception:
        finalized = set()

    month = config.get("month", "")
    if not month:
        st.caption("Month not configured.")
        return

    ytd_start = config.get("paths", {}).get("ytd_start_month", f"{month[:4]}-01")
    year, mon = int(month[:4]), int(month[5:7])
    sy, sm    = int(ytd_start[:4]), int(ytd_start[5:7])

    # ── Read reporting DB once: per-month status + meta ───────────────────────
    project_root = get_project_root()
    raw_db   = config.get("paths", {}).get("reporting_db", "data/reporting/reporting.db")
    rdb_path = Path(raw_db) if Path(raw_db).is_absolute() else project_root / raw_db

    # db_months: "YYYY-MM" -> is_finalized (True=from finalized/, False=from curated/)
    db_months: dict[str, bool] = {}
    db_meta_row = None

    if rdb_path.exists():
        try:
            import duckdb
            con = duckdb.connect(str(rdb_path), read_only=True)
            try:
                db_meta_row = con.execute(
                    "SELECT built_at, months_loaded, total_revenue_rows, latest_month "
                    "FROM reporting_db_meta LIMIT 1"
                ).fetchone()
                # Try new schema with is_finalized first; fall back to old schema
                try:
                    month_rows = con.execute(
                        "SELECT DISTINCT finalized_yyyymm, is_finalized FROM all_revenue"
                    ).fetchall()
                    for yyyymm, is_fin in month_rows:
                        s = str(yyyymm)
                        db_months[f"{s[:4]}-{s[4:]}"] = bool(is_fin)
                except Exception:
                    month_rows = con.execute(
                        "SELECT DISTINCT finalized_yyyymm FROM all_revenue"
                    ).fetchall()
                    for (yyyymm,) in month_rows:
                        s = str(yyyymm)
                        db_months[f"{s[:4]}-{s[4:]}"] = True
            finally:
                con.close()
        except Exception:
            pass

    # ── Badge row ─────────────────────────────────────────────────────────────
    # States:
    #   info    (blue)   — the selected reporting month
    #   pass    (green)  — finalized parquet exists
    #   warn    (yellow) — in reporting DB but not yet finalized (curated data)
    #   neutral (grey)   — not in DB, not finalized
    parts: list[str] = []
    y, m = sy, sm
    while (y, m) <= (year, mon):
        key = f"{y:04d}-{m:02d}"
        in_db        = key in db_months
        db_finalized = db_months.get(key, False)

        if key == month:
            parts.append(badge(key, "info"))
        elif key in finalized:
            parts.append(badge(f"✓ {key}", "pass"))
        elif in_db and not db_finalized:
            parts.append(badge(f"~ {key}", "warn"))
        else:
            parts.append(badge(f"✗ {key}", "neutral"))

        m += 1
        if m > 12:
            m, y = 1, y + 1

    badge_col, btn_col = st.columns([8, 1])
    with badge_col:
        st.markdown("  ".join(parts), unsafe_allow_html=True)
    with btn_col:
        if st.button("🔄 Rebuild DB", use_container_width=True, key="rebuild_reporting_db"):
            with st.spinner("Rebuilding reporting.db…"):
                try:
                    from src.reporting_db import build_reporting_db
                    with _project_cwd():
                        build_reporting_db(config)
                    st.success("Done.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Rebuild failed: {exc}")

    # ── Reporting DB status line ───────────────────────────────────────────────
    if not rdb_path.exists():
        st.markdown(
            badge("⚠ reporting.db missing — click Rebuild DB to create it", "warn"),
            unsafe_allow_html=True,
        )
        return

    if db_meta_row is None:
        st.markdown(badge("⚠ reporting.db unreadable or has no metadata", "warn"), unsafe_allow_html=True)
        return

    built_at, months_loaded, total_rows, latest_month_raw = db_meta_row
    built_str = str(built_at)[:16] if built_at else "—"

    def _to_dash(s: str) -> str:
        s = str(s)
        return f"{s[:4]}-{s[4:]}" if len(s) == 6 else s

    db_latest        = _to_dash(latest_month_raw) if latest_month_raw else None
    latest_finalized = max(finalized) if finalized else None

    if latest_finalized and db_latest and db_latest != latest_finalized:
        db_badge = badge(
            f"⚠ DB at {db_latest}, finalized at {latest_finalized} — rebuild needed", "warn"
        )
    else:
        db_badge = badge(f"✓ {db_latest or '—'}", "pass")

    st.markdown(
        f"{db_badge} &nbsp; "
        f"**{months_loaded or 0}** months &nbsp;·&nbsp; "
        f"**{int(total_rows or 0):,}** revenue rows &nbsp;·&nbsp; "
        f"built {built_str}",
        unsafe_allow_html=True,
    )
