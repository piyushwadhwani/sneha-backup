"""Excel Reports page — configure, run, and download monthly reports."""
from __future__ import annotations

import re
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

import streamlit as st

from src.ui.components.status import section_header, show_pipeline_result
from src.ui.services.pipeline_runner import PipelineRunner

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
_VERSION_RE = re.compile(r"^v(\d+)$")


def _list_versions(month_dir: Path) -> list[int]:
    if not month_dir.is_dir():
        return []
    out: list[int] = []
    for vdir in month_dir.iterdir():
        if not vdir.is_dir():
            continue
        m = _VERSION_RE.fullmatch(vdir.name)
        if m:
            out.append(int(m.group(1)))
    return sorted(out, reverse=True)


def _format_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def render(config: dict[str, Any]) -> None:
    section_header(
        "Excel Reports",
        "Generate and download the monthly financial report. "
        "Pulls cross-month figures from reporting.db.",
    )

    month = config.get("month", "")
    paths = config.get("paths", {})
    runner = PipelineRunner()

    if not month:
        st.warning("Pick a reporting month in the sidebar first.")
        return

    year, month_num = month.split("-")
    output_month_dir = Path(paths.get("output_root", "output")) / year / month_num
    readable_root = Path(paths.get("curated_readable_root", "data/curated_readable"))
    readable_month_dir = readable_root / year / month_num

    # ------------------------------------------------------------------ #
    # 1. Configure
    # ------------------------------------------------------------------ #
    st.subheader("1. Configure")

    templates_dir = PROJECT_ROOT / "templates"
    template_versions = []
    if templates_dir.exists():
        for d in sorted(templates_dir.iterdir()):
            if d.is_dir() and (d / "financial_report_template.xlsx").exists():
                template_versions.append(d.name)

    if not template_versions:
        st.error(
            "No report templates found under `templates/`. "
            "Create one with `python src/create_template.py`."
        )
        return

    cfg_template = config.get("template_version", "1")
    cfg_template_key = f"v{cfg_template}" if not str(cfg_template).startswith("v") else str(cfg_template)
    default_template_idx = template_versions.index(cfg_template_key) if cfg_template_key in template_versions else 0

    col_a, col_b, col_c = st.columns([1, 1, 1])
    with col_a:
        chosen_template = st.selectbox(
            "Template",
            template_versions,
            index=default_template_idx,
            help="Each template version pins a sheet/column layout. "
                 "Templates live in `templates/vN/financial_report_template.xlsx`.",
        )
    available_versions = _list_versions(readable_month_dir)
    if not available_versions:
        with col_b:
            st.selectbox(
                "Source curated version", ["— none on disk —"],
                disabled=True,
            )
        st.error(
            f"No curated_readable data on disk for {month} at `{readable_month_dir}`. "
            "Run the pipeline (Transform / Database page) before generating a report."
        )
        return

    with col_b:
        version_choice = st.selectbox(
            "Source curated version",
            available_versions,
            format_func=lambda v: f"v{v}",
            help="The report reads CSVs from `data/curated_readable/YYYY/MM/v{N}/`. "
                 "Default is the highest existing version.",
        )
    with col_c:
        refresh_db = st.checkbox(
            "Refresh reporting.db",
            value=True,
            help="Rebuilds the cross-month tables in `data/reporting/reporting.db` for "
                 "this month before generating the report. Disable only if you've just "
                 "rebuilt the DB.",
        )

    st.caption(
        f"**Financial Report** sheets sourced from CSVs: Revenue Summary, Revenue by Customer, "
        f"Revenue by Product, Order Backlog, GL Summary, YTD Revenue, YTD by Customer."
    )
    st.caption(
        "**Financial Report** additional sheets sourced from `reporting.db`: DB Trend, DB YTD Revenue, "
        "DB YTD by Customer, DB Item Cost Coverage."
    )

    st.divider()

    # ------------------------------------------------------------------ #
    # 2. Select reports
    # ------------------------------------------------------------------ #
    st.subheader("2. Select reports to refresh")

    report_options = [
        ("financial",       "Financial Report",  f"financial_report_{year}_{month_num}_v{version_choice}.xlsx"),
        ("customer_con",    "Customer CON",      f"customer_con_{year}_{month_num}_v{version_choice}.xlsx"),
        ("curated_revenue", "Curated Revenue",   f"curated_revenue_{year}_{month_num}_v{version_choice}.xlsx"),
    ]

    sel_cols = st.columns(len(report_options))
    selected_reports: list[str] = []
    for col, (key, label, filename) in zip(sel_cols, report_options):
        with col:
            checked = st.checkbox(
                label,
                value=True,
                key=f"report_select_{key}",
                help=f"Outputs `{filename}`",
            )
            if checked:
                selected_reports.append(key)

    st.divider()

    # ------------------------------------------------------------------ #
    # 3. Run
    # ------------------------------------------------------------------ #
    st.subheader("3. Run")

    run_col, db_col = st.columns([2, 1])
    with run_col:
        gen_label = (
            f"Generate {len(selected_reports)} selected report"
            f"{'s' if len(selected_reports) != 1 else ''} for {month} (v{version_choice})"
        )
        if st.button(
            gen_label,
            type="primary",
            use_container_width=True,
            disabled=not selected_reports,
        ):
            spinner_msg = (
                f"Generating {len(selected_reports)} report(s) for {year}-{month_num} v{version_choice}…"
            )
            with st.spinner(spinner_msg):
                result = runner.run_excel_refresh(
                    month,
                    selected_reports=selected_reports,
                    run_version=version_choice,
                    refresh_db=refresh_db,
                )
            show_pipeline_result(result)
            if result.success:
                st.success(
                    f"Generated {len(selected_reports)} report(s). Scroll down to download."
                )
                # Force a rerun so the downloads list reflects the new files.
                st.rerun()

    with db_col:
        if st.button("Rebuild reporting.db only", use_container_width=True,
                     help="Refreshes the DB without writing an xlsx. Useful after finalize."):
            with st.spinner("Rebuilding reporting.db…"):
                result = runner.rebuild_reporting_db(month=month)
            show_pipeline_result(result)

    st.divider()

    # ------------------------------------------------------------------ #
    # 4. Download
    # ------------------------------------------------------------------ #
    st.subheader("4. Generated reports")

    version_dir = output_month_dir / f"v{version_choice}"
    xlsx_files = sorted(version_dir.glob("*.xlsx"), key=lambda p: p.stat().st_mtime, reverse=True) \
        if version_dir.exists() else []

    if not xlsx_files:
        st.info(
            f"No .xlsx files under `{version_dir}` yet. "
            "Click *Generate report* above."
        )
    else:
        for xlsx in xlsx_files:
            stat = xlsx.stat()
            mtime = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            with st.container(border=True):
                c1, c2, c3 = st.columns([3, 1, 1])
                with c1:
                    st.markdown(f"**{xlsx.name}**")
                    st.caption(f"{_format_size(stat.st_size)} • modified {mtime}")
                    st.caption(f"`{xlsx}`")
                with c2:
                    try:
                        st.download_button(
                            "⬇ Download",
                            data=xlsx.read_bytes(),
                            file_name=xlsx.name,
                            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            key=f"dl_{xlsx.name}_{stat.st_mtime_ns}",
                            use_container_width=True,
                        )
                    except OSError as exc:
                        st.error(f"Read failed: {exc}")
                with c3:
                    if st.button("📂 Folder", key=f"open_{xlsx.name}_{stat.st_mtime_ns}",
                                 use_container_width=True):
                        try:
                            subprocess.Popen(["explorer", str(version_dir)])
                        except OSError:
                            st.info(f"Open manually: `{version_dir}`")

    # Templates reference (read-only)
    with st.expander("Templates on disk", expanded=False):
        rows = []
        for d in sorted(templates_dir.iterdir()) if templates_dir.exists() else []:
            if not d.is_dir():
                continue
            tpl = d / "financial_report_template.xlsx"
            if tpl.exists():
                rows.append({
                    "Version": d.name,
                    "Path": str(tpl),
                    "Size": _format_size(tpl.stat().st_size),
                })
        if rows:
            st.dataframe(rows, use_container_width=True, hide_index=True)
        else:
            st.info("No templates found.")
