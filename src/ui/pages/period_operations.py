"""Period Operations — consolidated UI page for the warehouse pipeline.

This page replaces every multi-step legacy UI flow.  It provides a single
workflow:

    1. View all known periods (control_period table + revenue row counts).
    2. Pick a period to work with (or initialize a new one).
    3. Upload raw xlsx files directly to data/raw/YYYY/MM/.
    4. Pick the steps to run (Update mappings / Load raw / Rebuild adjusted /
       Finalize / Unfinalize) and click ONE button.
    5. If mapping changes are detected, a diff preview appears and gates
       the SCD write until the user explicitly confirms.

Everything writes to data/warehouse.duckdb.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

import streamlit as st

from src import warehouse
from src.adjusted import rebuild_adjusted

_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

# Filenames the user is expected to upload (matches what load_period reads).
_RAW_UPLOAD_FILES: list[tuple[str, str]] = [
    ("revenue",  "revenue.xlsx"),
    ("backlog",  "order_backlog.xlsx"),
    ("gl",       "gl_transactions.xlsx"),
    ("misship",  "misship.xlsx"),
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent.parent


def _raw_dir_for(period: str, config: dict[str, Any]) -> Path:
    """Resolve data/raw/YYYY/MM/ for `period` ('YYYY-MM')."""
    paths = config.get("paths", {}) or {}
    raw_root = Path(paths.get("raw_root", "data/raw"))
    if not raw_root.is_absolute():
        raw_root = _project_root() / raw_root
    year, month = period.split("-")
    return raw_root / year / month


def _period_filename(period: str, key: str, config: dict[str, Any]) -> str:
    """Resolve the on-disk filename for an upload `key` from config (or fallback)."""
    paths = config.get("paths", {}) or {}
    fallback = {
        "revenue": "revenue.xlsx",
        "backlog": "order_backlog.xlsx",
        "gl":      "gl_transactions.xlsx",
        "misship": "misship.xlsx",
    }
    if key == "revenue":
        return paths.get("revenue_filename", fallback[key])
    if key == "backlog":
        return paths.get("backlog_filename", fallback[key])
    if key == "gl":
        return paths.get("gl_filename", fallback[key])
    return fallback["misship"]


def _all_periods(conn) -> list[dict]:
    """Return one dict per known period (control_period rows + fact counts)."""
    rows = conn.execute(
        "SELECT report_period, status, finalized_at, finalized_by, "
        "last_load_run_id, control_total_revenue, control_total_gl, updated_at "
        "FROM control_period ORDER BY report_period DESC"
    ).fetchall()
    out: list[dict] = []
    for r in rows:
        period = r[0]
        rev = conn.execute(
            "SELECT COUNT(*) FROM fact_revenue WHERE report_period = ?", [period]
        ).fetchone()[0]
        adj = conn.execute(
            "SELECT COUNT(*) FROM fact_revenue_adjusted WHERE report_period = ?",
            [period],
        ).fetchone()[0]
        out.append({
            "Period": period,
            "Status": r[1],
            "Last Loaded": str(r[7])[:19] if r[7] else "",
            "Finalized At": str(r[2])[:19] if r[2] else "",
            "Revenue Rows": int(rev),
            "Adjusted Rows": int(adj),
            "Control Total": float(r[5] or 0.0),
        })
    return out


def _list_files_in_raw_dir(raw_dir: Path) -> list[dict]:
    if not raw_dir.exists():
        return []
    rows: list[dict] = []
    for f in sorted(raw_dir.iterdir()):
        if not f.is_file():
            continue
        st_ = f.stat()
        rows.append({
            "File": f.name,
            "Size (KB)": round(st_.st_size / 1024, 1),
            "Modified": datetime.fromtimestamp(st_.st_mtime).strftime("%Y-%m-%d %H:%M"),
        })
    return rows


def _load_config_dict() -> dict[str, Any]:
    """Return active pipeline config as a plain dict."""
    if "active_config" in st.session_state:
        return st.session_state["active_config"]
    from src.ui.services.config_service import load_pipeline_config
    try:
        return load_pipeline_config()
    except Exception:
        return {"paths": {}}


# ---------------------------------------------------------------------------
# Section A — Period table + selector
# ---------------------------------------------------------------------------

def _render_period_table(periods: list[dict]) -> str | None:
    """Render the periods overview and return the selected period (if any)."""
    st.subheader("Periods")

    if not periods:
        st.info(
            "No periods in the warehouse yet. Use the **Initialize period** "
            "control below to create the first one."
        )
        return None

    st.dataframe(periods, use_container_width=True, hide_index=True)

    period_keys = [p["Period"] for p in periods]
    selected = st.selectbox(
        "Select a period to work with",
        period_keys,
        key="period_ops_selected",
    )
    return selected


def _render_initialize_block() -> None:
    """Allow the user to create a brand-new control_period row."""
    with st.expander("Initialize a new period", expanded=False):
        st.caption(
            "Creates an empty control_period row with status='EMPTY'. "
            "Files can then be uploaded and loaded for that period."
        )
        new_period = st.text_input(
            "Period (YYYY-MM)",
            value="",
            key="period_ops_new_period_input",
        )
        if st.button("Initialize period", key="period_ops_init_btn"):
            if not _MONTH_RE.match(new_period or ""):
                st.error("Period must be in YYYY-MM format.")
                return
            try:
                with warehouse.connect() as conn:
                    warehouse.init_schema(conn)
                    existing = conn.execute(
                        "SELECT 1 FROM control_period WHERE report_period = ?",
                        [new_period],
                    ).fetchone()
                    if existing:
                        st.warning(f"Period {new_period} already exists.")
                        return
                    conn.execute(
                        "INSERT INTO control_period (report_period, status, updated_at) "
                        "VALUES (?, 'EMPTY', CURRENT_TIMESTAMP)",
                        [new_period],
                    )
                st.success(f"Period {new_period} initialized (status=EMPTY).")
                st.rerun()
            except Exception as exc:
                st.error(f"Failed to initialize period: {exc}")


# ---------------------------------------------------------------------------
# Section B — Workspace (uploads + step checkboxes + Run button)
# ---------------------------------------------------------------------------

def _render_workspace(period: str, status: str, config: dict[str, Any]) -> None:
    st.subheader(f"Working on {period} ({status})")

    raw_dir = _raw_dir_for(period, config)
    raw_dir.mkdir(parents=True, exist_ok=True)
    st.caption(f"Raw uploads land in `{raw_dir}`.")

    # ---- Uploaders ----
    upload_cols = st.columns(len(_RAW_UPLOAD_FILES))
    for col, (key, default_name) in zip(upload_cols, _RAW_UPLOAD_FILES):
        filename = _period_filename(period, key, config)
        with col:
            uploaded = st.file_uploader(
                f"{key} ({filename})",
                type=["xlsx"],
                key=f"period_ops_upload_{period}_{key}",
            )
            if uploaded is not None:
                target = raw_dir / filename
                try:
                    target.write_bytes(uploaded.getbuffer())
                    st.toast(f"Saved {filename}", icon="✅")
                except OSError as exc:
                    st.error(f"Save failed: {exc}")

    # ---- File listing ----
    file_rows = _list_files_in_raw_dir(raw_dir)
    if file_rows:
        st.markdown("**Files in this period's raw folder:**")
        st.dataframe(file_rows, use_container_width=True, hide_index=True)
    else:
        st.caption("No files in the raw folder yet.")

    st.divider()

    # ---- Step checkboxes ----
    st.markdown("**Steps**")

    files_present = bool(file_rows)
    can_write = status != "FINAL"

    update_mappings = st.checkbox(
        "Update mappings",
        value=can_write,  # default ON when writable; OFF when FINAL
        key=f"period_ops_chk_update_{period}",
        disabled=not can_write,
        help="Read mappings/current/*.xlsx, compute SCD diff vs the warehouse, "
             "and apply (after a confirmation preview when changes exist).",
    )
    load_raw = st.checkbox(
        "Load raw",
        value=can_write and files_present,
        key=f"period_ops_chk_load_{period}",
        disabled=not can_write,
        help="Read data/raw/YYYY/MM/*.xlsx and rebuild fact_revenue / "
             "fact_backlog / fact_gl / fact_misship_ledger for this period.",
    )
    rebuild_adj = st.checkbox(
        "Rebuild adjusted",
        value=True,
        key=f"period_ops_chk_adj_{period}",
        help="Rebuild fact_revenue_adjusted for affected periods. Always "
             "allowed (adjusted is derived; FINAL periods are NOT gated).",
    )
    finalize_flag = st.checkbox(
        "Finalize",
        value=False,
        key=f"period_ops_chk_fin_{period}",
        disabled=status == "FINAL",
        help="Set status=FINAL, record finalized_at/by, snapshot mapping "
             "hashes. Refuses if already FINAL.",
    )
    unfinalize_flag = False
    reason = ""
    if status == "FINAL":
        unfinalize_flag = st.checkbox(
            "Unfinalize",
            value=False,
            key=f"period_ops_chk_unfin_{period}",
            help="Set status back to DRAFT. Always audited.",
        )
        if unfinalize_flag:
            reason = st.text_input(
                "Reason for unfinalize",
                value="",
                key=f"period_ops_unfin_reason_{period}",
            )

    st.divider()

    if st.button("Run Selected Steps", type="primary", key=f"period_ops_run_{period}"):
        _kickoff_run(
            period=period,
            config=config,
            unfinalize_flag=unfinalize_flag,
            unfinalize_reason=reason,
            update_mappings=update_mappings,
            load_raw=load_raw,
            rebuild_adj=rebuild_adj,
            finalize_flag=finalize_flag,
        )


def _kickoff_run(
    *,
    period: str,
    config: dict[str, Any],
    unfinalize_flag: bool,
    unfinalize_reason: str,
    update_mappings: bool,
    load_raw: bool,
    rebuild_adj: bool,
    finalize_flag: bool,
) -> None:
    """Start (or resume) the run sequence.

    If mapping updates are requested, compute the diff first. If non-empty,
    stash the pending state in session_state and rerun — the diff-preview
    block below picks it up and waits for explicit confirmation. Otherwise
    proceed straight through.
    """
    # Step 1 — Unfinalize first (if requested), since it gates writes.
    if unfinalize_flag:
        with st.status(f"Unfinalize {period}…", expanded=True) as status_ui:
            try:
                warehouse.unfinalize_period(period, "ui", unfinalize_reason or "", config)
                status_ui.update(label=f"Unfinalized {period}", state="complete")
            except Exception as exc:
                status_ui.update(label="Unfinalize failed", state="error")
                st.error(str(exc))
                return

    # Step 2 — Compute diff if "Update mappings" is checked
    if update_mappings:
        with st.spinner("Computing mapping diff…"):
            try:
                diff = warehouse.preview_mapping_diff(period, config)
            except Exception as exc:
                st.error(f"Diff preview failed: {exc}")
                return

        has_changes = any(
            (d.get("new", 0) + d.get("changed", 0) + d.get("removed", 0)) > 0
            for d in diff.values()
        )
        if has_changes:
            st.session_state["pending_diff"] = diff
            st.session_state["pending_steps"] = {
                "period":        period,
                "load_raw":      load_raw,
                "rebuild_adj":   rebuild_adj,
                "finalize":      finalize_flag,
            }
            st.rerun()
        # else: no changes — fall through to load/rebuild/finalize directly.

    _execute_remaining_steps(
        period=period,
        config=config,
        load_raw=load_raw,
        rebuild_adj=rebuild_adj,
        finalize_flag=finalize_flag,
        mappings_already_applied=False,  # no preview was needed
    )


def _execute_remaining_steps(
    *,
    period: str,
    config: dict[str, Any],
    load_raw: bool,
    rebuild_adj: bool,
    finalize_flag: bool,
    mappings_already_applied: bool,
) -> None:
    """Run Load raw / Rebuild adjusted / Finalize in order.

    Mappings have either been applied (mappings_already_applied=True),
    or were not requested at all. Either way load_period is called with
    update_mappings=False.
    """
    from src.load import load_period

    load_result = None
    if load_raw:
        with st.status(f"Load raw — {period}", expanded=True) as status_ui:
            try:
                load_result = load_period(
                    period, config,
                    update_mappings=False,
                    dry_run=False,
                )
                status_ui.write(
                    "Inserted: "
                    + ", ".join(
                        f"{k}={v:,}"
                        for k, v in load_result.rows_inserted.items()
                        if not k.startswith("fact_revenue_adjusted[")
                    )
                )
                status_ui.update(label=f"Loaded {period}", state="complete")
            except Exception as exc:
                status_ui.update(label="Load failed", state="error")
                st.error(str(exc))
                return

    if rebuild_adj and load_result is None:
        # Adjusted rebuild was not done via load — call it directly.
        with st.status(f"Rebuild adjusted — {period}", expanded=True) as status_ui:
            try:
                with warehouse.connect() as conn:
                    warehouse.init_schema(conn)
                    results = rebuild_adjusted(conn, [period])
                for p, counts in results.items():
                    status_ui.write(
                        f"{p}: deleted={counts['deleted']:,} inserted={counts['inserted']:,}"
                    )
                status_ui.update(label="Adjusted rebuilt", state="complete")
            except Exception as exc:
                status_ui.update(label="Rebuild failed", state="error")
                st.error(str(exc))
                return

    if finalize_flag:
        with st.status(f"Finalize {period}", expanded=True) as status_ui:
            try:
                res = warehouse.finalize_period(period, "ui", config)
                status_ui.write(
                    f"Finalized at {res['finalized_at']}, "
                    f"{len(res['mapping_sha256'])} mapping file hashes recorded."
                )
                status_ui.update(label=f"Finalized {period}", state="complete")
            except Exception as exc:
                status_ui.update(label="Finalize failed", state="error")
                st.error(str(exc))
                return

    st.success("All requested steps completed.")
    # Don't auto-rerun — let the user see the status containers.


# ---------------------------------------------------------------------------
# Section C — Mapping diff preview (renders when pending_diff is set)
# ---------------------------------------------------------------------------

def _render_diff_preview(config: dict[str, Any]) -> None:
    diff = st.session_state.get("pending_diff")
    if not diff:
        return

    pending = st.session_state.get("pending_steps", {})
    period = pending.get("period", "")

    st.warning(f"Mapping changes detected for **{period}** — review before applying.")

    for mapping_type, info in diff.items():
        n_new = info.get("new", 0)
        n_chg = info.get("changed", 0)
        n_rem = info.get("removed", 0)
        if (n_new + n_chg + n_rem) == 0:
            continue
        title = (
            f"{mapping_type}: {n_new} new, {n_chg} changed, {n_rem} removed"
        )
        with st.expander(title, expanded=False):
            tab_new, tab_chg, tab_rem = st.tabs(["New", "Changed", "Removed"])
            with tab_new:
                if info["new_rows"]:
                    st.dataframe(info["new_rows"], use_container_width=True, hide_index=True)
                    if n_new > len(info["new_rows"]):
                        st.caption(f"Showing first {len(info['new_rows'])} of {n_new}.")
                else:
                    st.caption("No new rows.")
            with tab_chg:
                if info["changed_rows"]:
                    flat = []
                    for entry in info["changed_rows"]:
                        row = {"_key": str(entry["key"])}
                        for k, v in entry["before"].items():
                            row[f"before.{k}"] = v
                        for k, v in entry["after"].items():
                            row[f"after.{k}"] = v
                        flat.append(row)
                    st.dataframe(flat, use_container_width=True, hide_index=True)
                    if n_chg > len(info["changed_rows"]):
                        st.caption(f"Showing first {len(info['changed_rows'])} of {n_chg}.")
                else:
                    st.caption("No changed rows.")
            with tab_rem:
                if info["removed_rows"]:
                    st.dataframe(info["removed_rows"], use_container_width=True, hide_index=True)
                    if n_rem > len(info["removed_rows"]):
                        st.caption(f"Showing first {len(info['removed_rows'])} of {n_rem}.")
                else:
                    st.caption("No removed rows.")

    c1, c2 = st.columns(2)
    with c1:
        if st.button(
            "Apply mapping changes and continue",
            type="primary",
            use_container_width=True,
            key="diff_preview_apply",
        ):
            try:
                with st.spinner("Applying SCD updates…"):
                    warehouse.apply_mapping_diff(period, config)
            except Exception as exc:
                st.error(f"apply_mapping_diff failed: {exc}")
                return
            st.success("Mapping changes applied. Continuing with remaining steps…")
            # Clear pending_diff and execute the remaining steps
            st.session_state.pop("pending_diff", None)
            steps = st.session_state.pop("pending_steps", {})
            _execute_remaining_steps(
                period=steps.get("period", period),
                config=config,
                load_raw=bool(steps.get("load_raw")),
                rebuild_adj=bool(steps.get("rebuild_adj")),
                finalize_flag=bool(steps.get("finalize")),
                mappings_already_applied=True,
            )
    with c2:
        if st.button(
            "Cancel run",
            use_container_width=True,
            key="diff_preview_cancel",
        ):
            st.session_state.pop("pending_diff", None)
            st.session_state.pop("pending_steps", None)
            st.info("Run cancelled. No changes applied.")
            st.rerun()


# ---------------------------------------------------------------------------
# Section D — Audit
# ---------------------------------------------------------------------------

def _render_audit(period: str) -> None:
    with st.expander("Recent audit_run entries", expanded=False):
        try:
            with warehouse.connect(read_only=True) as conn:
                rows = conn.execute(
                    "SELECT run_id, run_type, started_at, ended_at, "
                    "rows_deleted, rows_inserted, notes "
                    "FROM audit_run WHERE report_period = ? "
                    "ORDER BY started_at DESC LIMIT 20",
                    [period],
                ).fetchall()
        except Exception as exc:
            st.warning(f"Could not read audit_run: {exc}")
            return
        if not rows:
            st.caption("No audit_run rows for this period.")
            return
        display = [
            {
                "run_id": r[0][:8],
                "type": r[1],
                "started_at": str(r[2])[:19] if r[2] else "",
                "ended_at": str(r[3])[:19] if r[3] else "",
                "deleted": r[4],
                "inserted": r[5],
                "notes": (r[6] or "")[:140],
            }
            for r in rows
        ]
        st.dataframe(display, use_container_width=True, hide_index=True)


# ---------------------------------------------------------------------------
# Section E — Data preview
# ---------------------------------------------------------------------------

def _render_data_preview(period: str) -> None:
    with st.expander("Data preview (100 rows per table)", expanded=False):
        try:
            with warehouse.connect(read_only=True) as conn:
                t_rev, t_adj, t_mis = st.tabs([
                    "fact_revenue", "fact_revenue_adjusted", "fact_misship_ledger",
                ])
                with t_rev:
                    df = conn.execute(
                        "SELECT * FROM fact_revenue WHERE report_period = ? LIMIT 100",
                        [period],
                    ).fetchdf()
                    st.dataframe(df, use_container_width=True, hide_index=True)
                with t_adj:
                    df = conn.execute(
                        "SELECT * FROM fact_revenue_adjusted WHERE report_period = ? LIMIT 100",
                        [period],
                    ).fetchdf()
                    st.dataframe(df, use_container_width=True, hide_index=True)
                with t_mis:
                    df = conn.execute(
                        "SELECT * FROM fact_misship_ledger "
                        "WHERE report_period = ? OR origin_period = ? "
                        "OR deferred_to_period = ? LIMIT 100",
                        [period, period, period],
                    ).fetchdf()
                    st.dataframe(df, use_container_width=True, hide_index=True)
        except Exception as exc:
            st.warning(f"Preview failed: {exc}")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def render(config: dict[str, Any] | None = None) -> None:
    st.markdown("### Period Operations")
    st.caption(
        "One page for the warehouse pipeline: upload raw files, run the "
        "mapping diff, load facts, rebuild adjusted, finalize/unfinalize."
    )
    st.divider()

    cfg = config if isinstance(config, dict) else _load_config_dict()

    # Ensure schema exists so a fresh install can use this page.
    try:
        with warehouse.connect() as conn:
            warehouse.init_schema(conn)
            warehouse._ensure_mapping_sha_column(conn)
            periods = _all_periods(conn)
    except Exception as exc:
        st.error(f"Could not open warehouse: {exc}")
        return

    selected = _render_period_table(periods)
    _render_initialize_block()

    if not selected:
        return

    status = next((p["Status"] for p in periods if p["Period"] == selected), "EMPTY")

    st.divider()
    _render_workspace(selected, status, cfg)

    # Diff preview (only renders when pending_diff is in session_state)
    if st.session_state.get("pending_diff"):
        st.divider()
        _render_diff_preview(cfg)

    st.divider()
    _render_audit(selected)
    _render_data_preview(selected)
