"""Period Operations — single page for the warehouse pipeline.

Visual zones (top to bottom):

    ZONE 1  Page header                  — small title + (optional) FY filter
    ZONE 2  Period strip                 — clickable tiles of recent periods
    ZONE 3  Status banner                — one prose line, status-tinted
    ZONE 4  Selected-period detail       — actions (2/3) + KPI stack (1/3)
    ZONE 5  Mapping-diff modal           — only when session has pending_diff
    ZONE 6  Bottom expanders             — audit / data preview / full table

Behavioural notes:
  - Backend stays identical: warehouse.{preview,apply}_mapping_diff,
    load_period, rebuild_adjusted, finalize_period, unfinalize_period.
  - No new session-state keys beyond pending_diff / pending_steps and the
    selected_period (period_ops_selected).
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import streamlit as st

from src import warehouse
from src.adjusted import rebuild_adjusted
from src.ui.components import (
    PALETTE,
    compact_int,
    compact_money,
    format_period_short,
    kpi_card,
    pct_delta,
    period_card,
    status_banner,
    status_pill,
)

_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

# Filenames the user is expected to upload (matches what load_period reads).
_RAW_UPLOAD_FILES: list[tuple[str, str]] = [
    ("revenue", "revenue.xlsx"),
    ("backlog", "order_backlog.xlsx"),
    ("gl",      "gl_transactions.xlsx"),
    ("misship", "misship.xlsx"),
]

_PERIOD_STRIP_LIMIT = 12  # most-recent periods rendered as tiles


# ---------------------------------------------------------------------------
# Helpers — pure
# ---------------------------------------------------------------------------

def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent.parent


def _raw_dir_for(period: str, config: dict[str, Any]) -> Path:
    paths = config.get("paths", {}) or {}
    raw_root = Path(paths.get("raw_root", "data/raw"))
    if not raw_root.is_absolute():
        raw_root = _project_root() / raw_root
    year, month = period.split("-")
    return raw_root / year / month


def _period_filename(period: str, key: str, config: dict[str, Any]) -> str:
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


def _mappings_dir(config: dict[str, Any]) -> Path:
    paths = config.get("paths", {}) or {}
    p = Path(paths.get("mappings_current_dir", "mappings/current"))
    if not p.is_absolute():
        p = _project_root() / p
    return p


def _current_mappings_sha_json(config: dict[str, Any]) -> str:
    """Compute the same JSON sha-map that finalize_period stores."""
    d = _mappings_dir(config)
    sha_map: dict[str, str] = {}
    if d.exists():
        for p in sorted(d.glob("*.xlsx")):
            h = hashlib.sha256()
            try:
                with p.open("rb") as fh:
                    for chunk in iter(lambda: fh.read(65536), b""):
                        h.update(chunk)
                sha_map[p.name] = h.hexdigest()
            except OSError:
                continue
    return json.dumps(sha_map, sort_keys=True)


def _list_files_in_raw_dir(raw_dir: Path) -> list[dict]:
    if not raw_dir.exists():
        return []
    rows: list[dict] = []
    for f in sorted(raw_dir.iterdir()):
        if not f.is_file():
            continue
        st_ = f.stat()
        rows.append({
            "File":      f.name,
            "Size (KB)": round(st_.st_size / 1024, 1),
            "Modified":  datetime.fromtimestamp(st_.st_mtime).strftime("%Y-%m-%d %H:%M"),
        })
    return rows


def _load_config_dict() -> dict[str, Any]:
    if "active_config" in st.session_state:
        return st.session_state["active_config"]
    from src.ui.services.config_service import load_pipeline_config
    try:
        return load_pipeline_config()
    except Exception:
        return {"paths": {}}


def _days_since(dt_value: Any) -> int | None:
    if not dt_value:
        return None
    if isinstance(dt_value, str):
        try:
            dt_value = datetime.fromisoformat(dt_value[:19])
        except Exception:
            return None
    if isinstance(dt_value, datetime):
        return (datetime.now() - dt_value).days
    return None


# ---------------------------------------------------------------------------
# Warehouse reads (one place; cheap)
# ---------------------------------------------------------------------------

def _all_periods(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT report_period, status, finalized_at, finalized_by, "
        "       last_load_run_id, control_total_revenue, control_total_gl, "
        "       updated_at, mapping_sha256_json "
        "  FROM control_period ORDER BY report_period DESC"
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
        mis = conn.execute(
            "SELECT COUNT(*) FROM fact_misship_ledger "
            "WHERE origin_period = ? OR deferred_to_period = ?",
            [period, period],
        ).fetchone()[0]
        out.append({
            "period":            period,
            "status":            r[1],
            "finalized_at":      r[2],
            "finalized_by":      r[3],
            "last_load_run_id":  r[4],
            "control_total":     float(r[5] or 0.0),
            "control_total_gl":  float(r[6] or 0.0),
            "updated_at":        r[7],
            "mapping_sha_json":  r[8] or "",
            "revenue_rows":      int(rev),
            "adjusted_rows":     int(adj),
            "misship_rows":      int(mis),
        })
    return out


# ---------------------------------------------------------------------------
# ZONE 1 — Header
# ---------------------------------------------------------------------------

def _render_header(periods: list[dict]) -> str | None:
    """Render small title + (optional) fiscal-year filter. Returns selected FY."""
    col1, col2 = st.columns([3, 1])
    with col1:
        st.markdown(
            f'<div style="font-size:1.35rem;font-weight:600;color:#111827">'
            f'Period Operations</div>',
            unsafe_allow_html=True,
        )
    selected_fy: str | None = None
    with col2:
        years = sorted({p["period"][:4] for p in periods}, reverse=True)
        if len(years) > 1:
            options = ["All years"] + years
            selected_fy = st.selectbox(
                "Fiscal year",
                options,
                key="period_ops_fy_filter",
                label_visibility="collapsed",
            )
            if selected_fy == "All years":
                selected_fy = None
    return selected_fy


# ---------------------------------------------------------------------------
# ZONE 2 — Period strip
# ---------------------------------------------------------------------------

def _render_period_strip(periods: list[dict], selected: str | None) -> None:
    if not periods:
        return

    # Limit to most-recent N (periods already sorted DESC)
    strip = periods[:_PERIOD_STRIP_LIMIT]

    # Render in chunks of up to 6 per row so cards stay readable.
    per_row = 6
    for i in range(0, len(strip), per_row):
        chunk = strip[i:i + per_row]
        cols = st.columns(per_row)
        for col, period_row in zip(cols, chunk):
            with col:
                period_card(
                    period=period_row["period"],
                    status=period_row["status"],
                    revenue_rows=period_row["revenue_rows"],
                    control_total=period_row["control_total"],
                    is_selected=(period_row["period"] == selected),
                    on_select_key=f"strip_select_{period_row['period']}",
                )
        # Pad remaining columns visually with empty placeholders
        if len(chunk) < per_row:
            for _ in range(per_row - len(chunk)):
                pass  # empty col already exists from st.columns; no content

    # Fallback to a full table for users with many periods
    if len(periods) > _PERIOD_STRIP_LIMIT:
        with st.expander(
            f"Show all periods ({len(periods)} total)",
            expanded=False,
        ):
            _render_full_period_table(periods)


def _render_full_period_table(periods: list[dict]) -> None:
    """Fallback dataframe view of every period (collapsed by default)."""
    rows = [
        {
            "Period":         p["period"],
            "Status":         p["status"],
            "Last Loaded":    str(p["updated_at"])[:19] if p["updated_at"] else "",
            "Finalized At":   str(p["finalized_at"])[:19] if p["finalized_at"] else "",
            "Revenue Rows":   p["revenue_rows"],
            "Adjusted Rows":  p["adjusted_rows"],
            "Control Total":  p["control_total"],
        }
        for p in periods
    ]
    st.dataframe(
        rows,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Control Total": st.column_config.NumberColumn(format="$%.0f"),
        },
    )


# ---------------------------------------------------------------------------
# ZONE 3 — Status banner
# ---------------------------------------------------------------------------

def _compose_banner_message(period_row: dict, mappings_changed: bool) -> str:
    status = period_row["status"]
    name = format_period_short(period_row["period"])

    if status == "EMPTY":
        return f"{name} — upload revenue / backlog / GL to begin."

    if status == "DRAFT":
        d = _days_since(period_row.get("updated_at"))
        bits: list[str] = []
        if d is None:
            bits.append("not yet loaded")
        elif d == 0:
            bits.append("loaded today")
        elif d == 1:
            bits.append("loaded 1 day ago")
        else:
            bits.append(f"last loaded {d} days ago")
        if mappings_changed:
            bits.append("mappings have changed since")
        return f"{name} — " + " · ".join(bits)

    if status == "FINAL":
        when = ""
        if period_row.get("finalized_at"):
            try:
                dt = period_row["finalized_at"]
                if isinstance(dt, str):
                    dt = datetime.fromisoformat(dt[:19])
                when = dt.strftime("%b %d")
            except Exception:
                when = ""
        who = period_row.get("finalized_by") or "unknown"
        suffix = f" on {when}" if when else ""
        return f"{name} — finalized{suffix} by {who} · locked."

    return f"{name}"


def _render_status_banner(period_row: dict, mappings_changed: bool) -> None:
    message = _compose_banner_message(period_row, mappings_changed)
    status_banner(period_row["status"], message)


# ---------------------------------------------------------------------------
# ZONE 4 — Detail (left actions / right KPIs)
# ---------------------------------------------------------------------------

def _render_kpi_stack(period_row: dict, prior_row: dict | None) -> None:
    """Right column — stacked KPI cards with optional deltas vs prior period."""
    def _delta_for(curr: float, prior: float | None, label_suffix: str) -> tuple[str, bool] | None:
        if prior is None:
            return None
        d = pct_delta(curr, prior)
        if d is None:
            return None
        text, positive = d
        return (f"{text} vs {label_suffix}", positive)

    prior_label = format_period_short(prior_row["period"]).split()[0] if prior_row else ""

    rev_delta = _delta_for(
        period_row["revenue_rows"],
        prior_row["revenue_rows"] if prior_row else None,
        prior_label,
    )
    adj_delta = _delta_for(
        period_row["adjusted_rows"],
        prior_row["adjusted_rows"] if prior_row else None,
        prior_label,
    )
    mis_delta = _delta_for(
        period_row["misship_rows"],
        prior_row["misship_rows"] if prior_row else None,
        prior_label,
    )
    ctl_delta = _delta_for(
        period_row["control_total"],
        prior_row["control_total"] if prior_row else None,
        prior_label,
    )

    kpi_card(
        "Revenue rows",
        compact_int(period_row["revenue_rows"]),
        delta=rev_delta[0] if rev_delta else None,
        delta_positive=rev_delta[1] if rev_delta else None,
        accent=PALETTE["primary"],
    )
    kpi_card(
        "Adjusted rows",
        compact_int(period_row["adjusted_rows"]),
        delta=adj_delta[0] if adj_delta else None,
        delta_positive=adj_delta[1] if adj_delta else None,
    )
    kpi_card(
        "Misship rows",
        compact_int(period_row["misship_rows"]),
        delta=mis_delta[0] if mis_delta else None,
        delta_positive=mis_delta[1] if mis_delta else None,
    )
    kpi_card(
        "Control total",
        compact_money(period_row["control_total"]),
        delta=ctl_delta[0] if ctl_delta else None,
        delta_positive=ctl_delta[1] if ctl_delta else None,
    )


def _compose_run_label(
    period: str,
    *,
    update_mappings: bool,
    load_raw: bool,
    rebuild_adj: bool,
    finalize_flag: bool,
    unfinalize_flag: bool,
) -> tuple[str, bool]:
    """Return (button_label, disabled)."""
    any_step = update_mappings or load_raw or rebuild_adj or finalize_flag or unfinalize_flag
    if not any_step:
        return ("Select steps above", True)

    # Special-case the common phrasings
    if unfinalize_flag and not (load_raw or rebuild_adj or finalize_flag or update_mappings):
        return (f"Unfinalize {period}", False)
    if finalize_flag and load_raw:
        return (f"Load and finalize {period}", False)
    if update_mappings and load_raw and rebuild_adj and not finalize_flag:
        return ("Update mappings, load, and rebuild", False)
    if load_raw and not (update_mappings or finalize_flag) and rebuild_adj:
        return (f"Load {period} and rebuild adjusted", False)
    if load_raw and not (update_mappings or finalize_flag or rebuild_adj):
        return (f"Load {period}", False)
    if rebuild_adj and not (update_mappings or load_raw or finalize_flag):
        return (f"Rebuild adjusted for {period}", False)
    if finalize_flag and not (load_raw or rebuild_adj or update_mappings):
        return (f"Finalize {period}", False)

    # Generic combined label
    bits = []
    if unfinalize_flag:  bits.append("unfinalize")
    if update_mappings:  bits.append("update mappings")
    if load_raw:         bits.append("load")
    if rebuild_adj:      bits.append("rebuild adjusted")
    if finalize_flag:    bits.append("finalize")
    label = ", ".join(bits[:-1]) + (", and " + bits[-1] if len(bits) > 1 else bits[0])
    return (f"Run: {label}", False)


def _render_uploaders(period: str, raw_dir: Path, config: dict[str, Any]) -> None:
    st.markdown("**Upload raw files**")
    raw_dir.mkdir(parents=True, exist_ok=True)

    # 2 x 2 grid
    pairs = [
        (_RAW_UPLOAD_FILES[0], _RAW_UPLOAD_FILES[1]),
        (_RAW_UPLOAD_FILES[2], _RAW_UPLOAD_FILES[3]),
    ]
    for (a, b) in pairs:
        c1, c2 = st.columns(2)
        for col, (key, _default) in zip((c1, c2), (a, b)):
            filename = _period_filename(period, key, config)
            with col:
                uploaded = st.file_uploader(
                    f"{key}",
                    type=["xlsx"],
                    key=f"period_ops_upload_{period}_{key}",
                    label_visibility="visible",
                    help=f"Saved as {filename}",
                )
                if uploaded is not None:
                    target = raw_dir / filename
                    try:
                        target.write_bytes(uploaded.getbuffer())
                        st.toast(f"Saved {filename}", icon="✓")
                    except OSError as exc:
                        st.error(f"Save failed: {exc}")


def _render_files_on_disk(raw_dir: Path) -> list[dict]:
    file_rows = _list_files_in_raw_dir(raw_dir)
    if file_rows:
        items_html = "".join(
            f'<li style="display:flex;justify-content:space-between;'
            f'padding:4px 0;border-bottom:1px solid {PALETTE["gray_border"]}">'
            f'<span style="font-family:ui-monospace,monospace;font-size:0.85rem;'
            f'color:#111827">{r["File"]}</span>'
            f'<span style="color:{PALETTE["gray_text"]};font-size:0.80rem">'
            f'{r["Size (KB)"]} KB</span>'
            f'</li>'
            for r in file_rows
        )
        st.markdown(
            f'<div style="font-size:0.82rem;color:{PALETTE["gray_text"]};'
            f'margin-top:8px;margin-bottom:4px">Files on disk</div>'
            f'<ul style="list-style:none;padding:0;margin:0">{items_html}</ul>',
            unsafe_allow_html=True,
        )
    else:
        st.caption("No files in the raw folder yet.")
    return file_rows


def _render_actions_left(
    period: str,
    status: str,
    config: dict[str, Any],
    *,
    mappings_changed: bool,
    pending_diff_count: int,
) -> None:
    raw_dir = _raw_dir_for(period, config)

    _render_uploaders(period, raw_dir, config)
    file_rows = _render_files_on_disk(raw_dir)

    st.markdown(
        '<div style="height:14px"></div>', unsafe_allow_html=True,
    )

    files_present = bool(file_rows)
    can_write = status != "FINAL"

    # --- Step checkboxes --------------------------------------------------
    # Update mappings — hidden when FINAL (cannot write to mappings anyway).
    update_mappings = False
    if can_write:
        hint = ""
        if pending_diff_count > 0:
            hint = f"  ·  {pending_diff_count} changes detected"
        update_mappings = st.checkbox(
            f"Update mappings{hint}",
            value=True,
            key=f"period_ops_chk_update_{period}",
        )

    load_hint = ""
    if files_present:
        load_hint = f"  ·  {len(file_rows)} file(s) staged"
    load_raw = st.checkbox(
        f"Load raw{load_hint}",
        value=can_write and files_present,
        key=f"period_ops_chk_load_{period}",
        disabled=not can_write,
    )

    rebuild_adj = st.checkbox(
        "Rebuild adjusted",
        value=True,
        key=f"period_ops_chk_adj_{period}",
    )

    finalize_flag = False
    if status == "DRAFT":
        finalize_flag = st.checkbox(
            "Finalize  ·  locks this period",
            value=False,
            key=f"period_ops_chk_fin_{period}",
        )

    unfinalize_flag = False
    reason = ""
    if status == "FINAL":
        unfinalize_flag = st.checkbox(
            "Unfinalize",
            value=False,
            key=f"period_ops_chk_unfin_{period}",
            help="Re-opens the period for writes. Always audited.",
        )
        if unfinalize_flag:
            reason = st.text_input(
                "Reason",
                value="",
                key=f"period_ops_unfin_reason_{period}",
                placeholder="why are you re-opening this period?",
            )

    # --- Dynamic Run button ----------------------------------------------
    label, disabled = _compose_run_label(
        period,
        update_mappings=update_mappings,
        load_raw=load_raw,
        rebuild_adj=rebuild_adj,
        finalize_flag=finalize_flag,
        unfinalize_flag=unfinalize_flag,
    )

    st.markdown('<div style="height:8px"></div>', unsafe_allow_html=True)
    if st.button(
        label,
        type="primary",
        disabled=disabled,
        use_container_width=True,
        key=f"period_ops_run_{period}",
    ):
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


def _render_detail_zone(
    period_row: dict,
    prior_row: dict | None,
    config: dict[str, Any],
    *,
    mappings_changed: bool,
) -> None:
    period = period_row["period"]
    status = period_row["status"]

    left_col, right_col = st.columns([2, 1])
    with left_col:
        _render_actions_left(
            period,
            status,
            config,
            mappings_changed=mappings_changed,
            pending_diff_count=0,  # cheap to compute live; left at 0 to avoid blocking reads
        )
    with right_col:
        _render_kpi_stack(period_row, prior_row)


# ---------------------------------------------------------------------------
# Run orchestration (preserves Phase 4 behaviour exactly)
# ---------------------------------------------------------------------------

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
    # Step 1 — Unfinalize first (if requested), since it gates writes.
    if unfinalize_flag:
        with st.status(f"Unfinalize {period}", expanded=True) as status_ui:
            try:
                warehouse.unfinalize_period(period, "ui", unfinalize_reason or "", config)
                status_ui.update(label=f"Unfinalized {period}", state="complete")
            except Exception as exc:
                status_ui.update(label="Unfinalize failed", state="error")
                st.error(str(exc))
                return

    # Step 2 — Compute diff if "Update mappings" is checked.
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
                "period":      period,
                "load_raw":    load_raw,
                "rebuild_adj": rebuild_adj,
                "finalize":    finalize_flag,
            }
            st.rerun()

    _execute_remaining_steps(
        period=period,
        config=config,
        load_raw=load_raw,
        rebuild_adj=rebuild_adj,
        finalize_flag=finalize_flag,
        mappings_already_applied=False,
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
    from src.load import load_period

    with st.status("Running selected steps", expanded=True) as status_ui:
        load_result = None
        try:
            if load_raw:
                status_ui.write("Loading raw files…")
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

            if rebuild_adj and load_result is None:
                status_ui.write("Rebuilding adjusted…")
                with warehouse.connect() as conn:
                    warehouse.init_schema(conn)
                    results = rebuild_adjusted(conn, [period])
                for p, counts in results.items():
                    status_ui.write(
                        f"  {p}: deleted={counts['deleted']:,} inserted={counts['inserted']:,}"
                    )

            if finalize_flag:
                status_ui.write(f"Finalizing {period}…")
                res = warehouse.finalize_period(period, "ui", config)
                status_ui.write(
                    f"  finalized at {res['finalized_at']}, "
                    f"{len(res['mapping_sha256'])} mapping hashes recorded."
                )

            status_ui.update(label="All requested steps completed.", state="complete")
        except Exception as exc:
            status_ui.update(label="Run failed", state="error")
            with st.expander("Exception detail", expanded=True):
                st.exception(exc)


# ---------------------------------------------------------------------------
# ZONE 5 — Mapping diff modal
# ---------------------------------------------------------------------------

def _diff_column(
    title: str, color: str, bg: str, count: int, rows: list[dict], detail_renderer
) -> None:
    st.markdown(
        f"""
        <div style="background:{bg};border:1px solid {color}66;
                    border-radius:8px;padding:10px 12px;margin-bottom:8px">
          <div style="display:flex;justify-content:space-between;
                      align-items:baseline;margin-bottom:6px">
            <span style="font-weight:600;color:{color}">{title}</span>
            <span style="color:{color};font-size:1.3rem;font-weight:700">{count}</span>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if count == 0:
        return
    detail_renderer(rows)


def _render_diff_preview(config: dict[str, Any]) -> None:
    diff = st.session_state.get("pending_diff")
    if not diff:
        return

    pending = st.session_state.get("pending_steps", {})
    period = pending.get("period", "")

    st.markdown(
        f"""
        <div style="background:{PALETTE['amber_bg']};
                    border-left:4px solid {PALETTE['amber']};
                    color:#111827;padding:12px 16px;border-radius:6px;
                    margin:6px 0 12px 0">
          <strong style="color:{PALETTE['amber']}">Mapping changes detected</strong>
          <span style="margin:0 8px;color:#9ca3af">·</span>
          <span>Review before applying — {format_period_short(period)}</span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    for mapping_type, info in diff.items():
        n_new = info.get("new", 0)
        n_chg = info.get("changed", 0)
        n_rem = info.get("removed", 0)
        if (n_new + n_chg + n_rem) == 0:
            continue

        with st.expander(
            f"{mapping_type}  ·  {n_new} new, {n_chg} changed, {n_rem} removed",
            expanded=False,
        ):
            c_new, c_chg, c_rem = st.columns(3)

            def _df_render(rows):
                if rows:
                    st.dataframe(rows, use_container_width=True, hide_index=True)

            def _chg_render(rows):
                if rows:
                    flat = []
                    for entry in rows:
                        row = {"_key": str(entry["key"])}
                        for k, v in entry["before"].items():
                            row[f"before.{k}"] = v
                        for k, v in entry["after"].items():
                            row[f"after.{k}"] = v
                        flat.append(row)
                    st.dataframe(flat, use_container_width=True, hide_index=True)

            with c_new:
                _diff_column(
                    "New", PALETTE["green"], PALETTE["green_bg"],
                    n_new, info.get("new_rows", []), _df_render,
                )
            with c_chg:
                _diff_column(
                    "Changed", PALETTE["amber"], PALETTE["amber_bg"],
                    n_chg, info.get("changed_rows", []), _chg_render,
                )
            with c_rem:
                _diff_column(
                    "Removed", PALETTE["red"], PALETTE["red_bg"],
                    n_rem, info.get("removed_rows", []), _df_render,
                )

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
# ZONE 6 — Bottom expanders
# ---------------------------------------------------------------------------

def _render_audit(period: str) -> None:
    with st.expander("Audit trail", expanded=False):
        try:
            with warehouse.connect(read_only=True) as conn:
                rows = conn.execute(
                    "SELECT run_id, run_type, started_at, ended_at, "
                    "       rows_deleted, rows_inserted, notes "
                    "  FROM audit_run WHERE report_period = ? "
                    " ORDER BY started_at DESC LIMIT 20",
                    [period],
                ).fetchall()
        except Exception as exc:
            st.warning(f"Could not read audit_run: {exc}")
            return
        if not rows:
            st.caption("No audit_run rows for this period.")
            return

        display = []
        for r in rows:
            started, ended = r[2], r[3]
            duration = ""
            try:
                if isinstance(started, str):
                    started = datetime.fromisoformat(started[:19])
                if isinstance(ended, str):
                    ended = datetime.fromisoformat(ended[:19])
                if started and ended:
                    duration = f"{(ended - started).total_seconds():.1f}s"
            except Exception:
                duration = ""
            display.append({
                "run_id":   r[0][:8],
                "type":     r[1],
                "started":  started,
                "duration": duration,
                "deleted":  r[4],
                "inserted": r[5],
                "notes":    (r[6] or "")[:140],
            })

        st.dataframe(
            display,
            use_container_width=True,
            hide_index=True,
            column_config={
                "started":  st.column_config.DatetimeColumn(format="YYYY-MM-DD HH:mm:ss"),
                "deleted":  st.column_config.NumberColumn(format="%d"),
                "inserted": st.column_config.NumberColumn(format="%d"),
            },
        )


def _render_data_preview(period: str) -> None:
    with st.expander("Data preview (100 rows per table)", expanded=False):
        try:
            with warehouse.connect(read_only=True) as conn:
                t_rev, t_adj, t_mis = st.tabs([
                    "fact_revenue", "fact_revenue_adjusted", "fact_misship_ledger",
                ])

                # Common money-column formatting attempts (only applied if present)
                money_format = st.column_config.NumberColumn(format="$%.2f")

                with t_rev:
                    df = conn.execute(
                        "SELECT * FROM fact_revenue WHERE report_period = ? LIMIT 100",
                        [period],
                    ).fetchdf()
                    money_cols = [c for c in df.columns if any(
                        tok in c.lower() for tok in ("revenue", "amount", "cost", "$"))]
                    cfg = {c: money_format for c in money_cols}
                    st.dataframe(df, use_container_width=True, hide_index=True, column_config=cfg)

                with t_adj:
                    df = conn.execute(
                        "SELECT * FROM fact_revenue_adjusted WHERE report_period = ? LIMIT 100",
                        [period],
                    ).fetchdf()
                    money_cols = [c for c in df.columns if any(
                        tok in c.lower() for tok in ("revenue", "amount", "cost", "$"))]
                    cfg = {c: money_format for c in money_cols}
                    st.dataframe(df, use_container_width=True, hide_index=True, column_config=cfg)

                with t_mis:
                    df = conn.execute(
                        "SELECT * FROM fact_misship_ledger "
                        " WHERE report_period = ? OR origin_period = ? "
                        "    OR deferred_to_period = ? LIMIT 100",
                        [period, period, period],
                    ).fetchdf()
                    money_cols = [c for c in df.columns if any(
                        tok in c.lower() for tok in ("revenue", "amount", "cost", "$"))]
                    cfg = {c: money_format for c in money_cols}
                    st.dataframe(df, use_container_width=True, hide_index=True, column_config=cfg)
        except Exception as exc:
            st.warning(f"Preview failed: {exc}")


# ---------------------------------------------------------------------------
# Empty state
# ---------------------------------------------------------------------------

def _render_empty_state() -> None:
    st.markdown(
        f"""
        <div style="background:{PALETTE['white']};
                    border:1px dashed {PALETTE['gray_border']};
                    border-radius:10px;
                    padding:36px 24px;
                    text-align:center;
                    margin:24px auto;
                    max-width:540px">
          <div style="font-size:1.1rem;font-weight:600;color:#111827;
                      margin-bottom:6px">No periods yet</div>
          <div style="color:{PALETTE['gray_text']};margin-bottom:18px">
            Pick a month and click Initialize to begin.
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    c1, c2, c3 = st.columns([1, 1, 1])
    with c2:
        new_period = st.text_input(
            "Period (YYYY-MM)",
            value="",
            key="period_ops_new_period_input",
            placeholder="2026-05",
            label_visibility="collapsed",
        )
        if st.button(
            "Initialize period",
            key="period_ops_init_btn",
            type="primary",
            use_container_width=True,
        ):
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
                st.session_state["period_ops_selected"] = new_period
                st.rerun()
            except Exception as exc:
                st.error(f"Failed to initialize period: {exc}")


def _render_initialize_inline() -> None:
    """Compact Initialize control shown below the strip when periods exist."""
    with st.expander("Initialize a new period", expanded=False):
        new_period = st.text_input(
            "Period (YYYY-MM)",
            value="",
            key="period_ops_new_period_input",
            placeholder="2026-05",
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
                st.success(f"Period {new_period} initialized.")
                st.session_state["period_ops_selected"] = new_period
                st.rerun()
            except Exception as exc:
                st.error(f"Failed to initialize period: {exc}")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def render(config: dict[str, Any] | None = None) -> None:
    cfg = config if isinstance(config, dict) else _load_config_dict()

    try:
        with warehouse.connect() as conn:
            warehouse.init_schema(conn)
            warehouse._ensure_mapping_sha_column(conn)
            periods = _all_periods(conn)
    except Exception as exc:
        st.error(f"Could not open warehouse: {exc}")
        return

    # --- ZONE 1: Header ----------------------------------------------------
    fy_filter = _render_header(periods)
    if fy_filter:
        periods = [p for p in periods if p["period"].startswith(fy_filter)]

    # Empty state — no periods yet
    if not periods:
        _render_empty_state()
        return

    # Default selection = first (most-recent) period if none chosen yet
    if "period_ops_selected" not in st.session_state:
        st.session_state["period_ops_selected"] = periods[0]["period"]

    # Coerce selection if the chosen period was filtered out
    valid_periods = {p["period"] for p in periods}
    if st.session_state["period_ops_selected"] not in valid_periods:
        st.session_state["period_ops_selected"] = periods[0]["period"]

    selected_period = st.session_state["period_ops_selected"]
    selected_row = next(p for p in periods if p["period"] == selected_period)

    # Determine prior period (for KPI deltas) — chronologically prior
    prior_row: dict | None = None
    for p in periods:
        if p["period"] < selected_period:
            prior_row = p  # periods are DESC, so first one less-than is closest prior
            break

    # --- ZONE 2: Period strip ---------------------------------------------
    _render_period_strip(periods, selected_period)
    _render_initialize_inline()

    st.markdown('<div style="height:6px"></div>', unsafe_allow_html=True)

    # Compute "mappings changed since last load" indicator
    current_sha_json = _current_mappings_sha_json(cfg)
    mappings_changed = bool(
        selected_row.get("mapping_sha_json")
        and current_sha_json != selected_row["mapping_sha_json"]
    )

    # --- ZONE 3: Status banner -------------------------------------------
    _render_status_banner(selected_row, mappings_changed)

    # --- ZONE 4: Detail (actions + KPIs) ---------------------------------
    _render_detail_zone(
        selected_row, prior_row, cfg,
        mappings_changed=mappings_changed,
    )

    # --- ZONE 5: Diff modal (only when pending_diff is set) --------------
    if st.session_state.get("pending_diff"):
        st.markdown('<div style="height:12px"></div>', unsafe_allow_html=True)
        _render_diff_preview(cfg)

    # --- ZONE 6: Bottom expanders ----------------------------------------
    st.markdown('<div style="height:12px"></div>', unsafe_allow_html=True)
    _render_audit(selected_period)
    _render_data_preview(selected_period)
