"""Page 6 — Download Reports (Phase 12 framework-driven).

Renders a categorized grid of every report registered with
``src.reports.registry``.  Each card shows the report name + description,
last refresh time, and three actions: Refresh, Preview/Download, Open.
"""
from __future__ import annotations

import io
import zipfile
from datetime import datetime

import streamlit as st

from src import warehouse
from src.reports import (
    Category,
    Report,
    refresh_all,
    refresh_one,
    registry,
)
from src.reports import cache as report_cache
from src.ui.components import (
    format_period_short,
    section_title,
)
from src.ui.services.page_helpers import (
    page_setup,
    require_period,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_CATEGORY_LABELS = ["All"] + [c.value for c in Category]


def _last_refresh(report_id: str) -> str | None:
    """Look up the most recent audit_run for this report."""
    try:
        with warehouse.connect(read_only=True) as conn:
            row = conn.execute(
                "SELECT MAX(ended_at) FROM audit_run "
                " WHERE run_type='report_refresh' "
                "   AND notes LIKE ?",
                [f"%report_id={report_id}%"],
            ).fetchone()
    except Exception:
        return None
    if not row or not row[0]:
        return None
    val = row[0]
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d %H:%M")
    return str(val)


def _render_param_form(report: Report, default_period: str,
                       key_prefix: str) -> dict:
    """Render input widgets for every ReportParam.  Returns param dict."""
    params: dict = {}
    for p in report.parameters:
        key = f"{key_prefix}__{p.name}"
        if p.type == "period":
            params[p.name] = st.text_input(
                p.display_label(), value=default_period,
                key=key, help=p.help,
            )
        elif p.type == "bool":
            default_val = bool(p.default) if p.default is not None else False
            params[p.name] = st.checkbox(
                p.display_label(), value=default_val,
                key=key, help=p.help,
            )
        elif p.type == "int":
            default_val = int(p.default) if p.default is not None else 0
            params[p.name] = st.number_input(
                p.display_label(), value=default_val, step=1,
                key=key, help=p.help,
            )
        elif p.type == "enum":
            choices = p.choices or []
            idx = 0
            if p.default is not None and p.default in choices:
                idx = choices.index(p.default)
            params[p.name] = st.selectbox(
                p.display_label(), choices, index=idx,
                key=key, help=p.help,
            )
        else:  # str
            params[p.name] = st.text_input(
                p.display_label(),
                value=str(p.default) if p.default is not None else "",
                key=key, help=p.help,
            )
    return params


def _xlsx_mime() -> str:
    return ("application/vnd.openxmlformats-"
            "officedocument.spreadsheetml.sheet")


def _column_config_from_schema(report: Report) -> dict:
    """Map ExcelSchema column formats to st.column_config for the preview."""
    cfg: dict = {}
    if report.excel_schema is None or report.excel_schema.columns is None:
        return cfg
    for col in report.excel_schema.columns:
        fmt = col.fmt or ""
        if "%" in fmt:
            cfg[col.source_col] = st.column_config.NumberColumn(
                col.label, format="%.1f%%",
            )
        elif "$" in fmt:
            cfg[col.source_col] = st.column_config.NumberColumn(
                col.label, format="$%.2f",
            )
        elif "#" in fmt:
            cfg[col.source_col] = st.column_config.NumberColumn(
                col.label, format="%d",
            )
        else:
            cfg[col.source_col] = st.column_config.Column(col.label)
    return cfg


# ---------------------------------------------------------------------------
# Card rendering
# ---------------------------------------------------------------------------

def _render_card(report: Report, period: str, config: dict) -> None:
    """Render a single report card with inline Refresh / Preview / Download."""
    state_key = f"rpt_state__{report.id}"
    snapshot = st.session_state.get(state_key)

    with st.container(border=True):
        st.markdown(f"**{report.name}**")
        st.caption(f"`{report.id}` · {report.category.value}")
        if report.description:
            st.write(report.description)

        last = _last_refresh(report.id)
        if last:
            st.caption(f"Last refreshed: {last}")
        else:
            st.caption("Last refreshed: —")

        params = _render_param_form(report, period, key_prefix=f"card_{report.id}")

        c1, c2, c3 = st.columns(3)
        with c1:
            if st.button("Refresh", key=f"rpt_refresh__{report.id}",
                         use_container_width=True):
                with st.spinner(f"Refreshing {report.name}..."):
                    result = refresh_one(
                        report.id, params, config, force=True,
                    )
                st.session_state[state_key] = result
                snapshot = result

        with c2:
            preview_clicked = st.button(
                "Preview", key=f"rpt_preview__{report.id}",
                use_container_width=True,
            )
            if preview_clicked:
                with st.spinner(f"Loading {report.name}..."):
                    result = refresh_one(
                        report.id, params, config, force=False,
                    )
                st.session_state[state_key] = result
                snapshot = result

        with c3:
            xlsx_bytes = snapshot.bytes if snapshot is not None else None
            if xlsx_bytes:
                st.download_button(
                    "Download",
                    data=xlsx_bytes,
                    file_name=f"{period}_{report.id}.xlsx",
                    mime=_xlsx_mime(),
                    use_container_width=True,
                    key=f"rpt_dl__{report.id}",
                )
            else:
                st.button("Download", key=f"rpt_dl_disabled__{report.id}",
                          use_container_width=True, disabled=True)

        if snapshot is not None:
            if snapshot.error:
                st.error(snapshot.error)
            elif snapshot.preview_df is not None and snapshot.preview_df.height > 0:
                cap = "Cached" if snapshot.cache_hit else "Live"
                st.caption(
                    f"{cap} preview · {snapshot.preview_df.height:,} rows · "
                    f"{snapshot.duration_ms} ms"
                )
                with st.expander("Preview (first 100 rows)", expanded=False):
                    st.dataframe(
                        snapshot.preview_df.to_pandas(),
                        use_container_width=True, hide_index=True,
                        column_config=_column_config_from_schema(report),
                    )
            else:
                st.caption("No rows returned.")


# ---------------------------------------------------------------------------
# Page entrypoint
# ---------------------------------------------------------------------------

def render() -> None:
    ctx = page_setup()
    period = require_period()
    if not period:
        return

    config = ctx["config"]

    _title_col, action_col = section_title(
        "6. Download Reports",
        lead=format_period_short(period),
        action=True,
    )
    assert action_col is not None  # narrows type for the with-block below
    with action_col:
        if st.button("Refresh All", type="primary",
                     use_container_width=True, key="dl_refresh_all"):
            with st.status(f"Refreshing all reports for {period}...",
                           expanded=True) as status:
                status.write(f"Restating {len(registry)} report models in a "
                             "single SQLMesh plan call.")
                results = refresh_all(period, config, force=True)
                ok = sum(1 for r in results.values() if r.error is None)
                err = len(results) - ok
                status.write(f"Completed {ok}/{len(results)} reports "
                             f"({err} errors).")
                status.update(label=f"Refresh All done ({ok}/{len(results)})",
                              state="complete")
            # Stash latest snapshots so cards show preview/download immediately.
            for rid, r in results.items():
                st.session_state[f"rpt_state__{rid}"] = r

    # Filter row
    fcol1, fcol2 = st.columns([2, 4])
    with fcol1:
        category_label = st.selectbox(
            "Category", _CATEGORY_LABELS, key="dl_category",
        )
    with fcol2:
        search = st.text_input(
            "Search", value="", key="dl_search",
            placeholder="Filter by report name or id…",
        ).strip().lower()

    # Filter reports
    visible: list[Report] = []
    for r in registry.get_all():
        if category_label != "All" and r.category.value != category_label:
            continue
        if search and (search not in r.name.lower()
                       and search not in r.id.lower()
                       and search not in r.description.lower()):
            continue
        visible.append(r)

    if not visible:
        st.info("No reports match the current filters.")
        return

    section_title(f"{len(visible)} report(s)")

    # Grid: 2 cards per row
    cols_per_row = 2
    for i in range(0, len(visible), cols_per_row):
        row = st.columns(cols_per_row)
        for col, report in zip(row, visible[i:i + cols_per_row]):
            with col:
                _render_card(report, period, config)

    # Footer: Download All as ZIP
    st.write("")
    if st.button("Download All Reports (ZIP)",
                 use_container_width=True, key="dl_zip"):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for r in visible:
                model_sha = report_cache.model_sha_for(r.sqlmesh_model)
                params = {r.period_param: period}
                for p in r.parameters:
                    if p.name not in params and p.default is not None:
                        params[p.name] = p.default
                data = report_cache.read(r.id, params, model_sha)
                if data is None:
                    # Skip uncached — invite user to Refresh All first.
                    continue
                zf.writestr(f"{period}_{r.id}.xlsx", data)
        zip_bytes = buf.getvalue()
        if not zip_bytes or zip_bytes == b"PK\x05\x06\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00":
            st.warning("No cached reports yet. Click Refresh All first.")
        else:
            st.download_button(
                "Save ZIP",
                data=zip_bytes,
                file_name=f"{period}_reports.zip",
                mime="application/zip",
                use_container_width=True,
                key="dl_zip_save",
            )


render()
