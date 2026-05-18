"""Page 4 — Build & Run.

Invokes src.load.load_period and shows the last build summary + log.
"""
from __future__ import annotations

from datetime import datetime
from inspect import signature

import streamlit as st

from src import warehouse
from src.adjusted import rebuild_adjusted
from src.ui.components import (
    compact_int,
    compact_money,
    format_period_short,
    kpi_card,
    page_title,
    section_title,
    status_banner,
)
from src.ui.services.page_helpers import (
    page_setup,
    require_period,
)


def _supports_dry_run() -> bool:
    try:
        from src.load import load_period
        return "dry_run" in signature(load_period).parameters
    except Exception:
        return False


def _last_build_row(period: str) -> dict | None:
    with warehouse.connect(read_only=True) as conn:
        row = conn.execute(
            "SELECT run_id, started_at, ended_at, rows_inserted, rows_deleted, "
            "       notes "
            "  FROM audit_run "
            " WHERE report_period = ? AND run_type = 'load' "
            " ORDER BY started_at DESC LIMIT 1",
            [period],
        ).fetchone()
    if not row:
        return None
    return {
        "run_id":      row[0],
        "started_at":  row[1],
        "ended_at":    row[2],
        "rows_inserted": int(row[3] or 0),
        "rows_deleted":  int(row[4] or 0),
        "notes":         row[5] or "",
    }


def _table_counts(period: str) -> dict:
    out = {"revenue": 0, "backlog": 0, "gl": 0, "misship": 0}
    try:
        with warehouse.connect(read_only=True) as conn:
            for key, table, period_col in (
                ("revenue", "fact_revenue", "report_period"),
                ("backlog", "fact_backlog", "report_period"),
                ("gl",      "fact_gl",      "report_period"),
            ):
                out[key] = conn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE {period_col} = ?",
                    [period],
                ).fetchone()[0]
            out["misship"] = conn.execute(
                "SELECT COUNT(*) FROM fact_misship_ledger "
                " WHERE origin_period = ? OR deferred_to_period = ?",
                [period, period],
            ).fetchone()[0]
    except Exception:
        pass
    return out


def _last_run_steps(period: str, run_id: str | None) -> list[dict]:
    """Return audit_run rows tied to this build (the load + cascaded rebuilds)."""
    if not run_id:
        return []
    with warehouse.connect(read_only=True) as conn:
        rows = conn.execute(
            "SELECT run_type, started_at, ended_at, rows_inserted, rows_deleted, "
            "       notes "
            "  FROM audit_run "
            " WHERE triggered_by_run_id = ? OR run_id = ? "
            " ORDER BY started_at",
            [run_id, run_id],
        ).fetchall()
    return [
        {
            "type":       r[0],
            "started_at": r[1],
            "ended_at":   r[2],
            "inserted":   int(r[3] or 0),
            "deleted":    int(r[4] or 0),
            "notes":      r[5] or "",
        }
        for r in rows
    ]


def _render_build_log(period: str, last: dict | None) -> None:
    section_title("Build Log (Last Run)")
    steps = _last_run_steps(period, last["run_id"] if last else None)
    if not steps:
        st.caption("No build run recorded yet for this period.")
        return
    import html as _h
    items = []
    for s in steps:
        icon = "&#10003;" if s["ended_at"] else "&#8987;"
        meta = (
            f"inserted={s['inserted']:,}"
            + (f" · deleted={s['deleted']:,}" if s['deleted'] else "")
        )
        label = _h.escape(f"{s['type']}")
        items.append(
            f'<li>'
            f'<span class="step-status icon-ok">{icon}</span>'
            f'<span class="step-label">{label}</span>'
            f'<span class="step-meta">{meta}</span>'
            f'</li>'
        )
    st.html(f'<ul class="step-list">{"".join(items)}</ul>')


def _execute_build(
    period: str,
    *,
    config: dict,
    full_refresh: bool,
    validate_after: bool,
    auto_finalize: bool,
    dry_run: bool,
) -> None:
    from src.load import load_period

    with st.status(f"Building {period}…", expanded=True) as ui:
        try:
            ui.write("Calling load_period(update_mappings=True)…")
            kw = dict(update_mappings=True)
            if _supports_dry_run():
                kw["dry_run"] = dry_run
            result = load_period(period, config, **kw)

            for key, val in result.rows_inserted.items():
                if not key.startswith("fact_revenue_adjusted["):
                    ui.write(f"  inserted {val:,} into {key}")

            if not dry_run:
                # rebuild_adjusted is also kicked by load_period; this is a
                # belt-and-braces re-run scoped to the chosen period only.
                try:
                    with warehouse.connect() as conn:
                        warehouse.init_schema(conn)
                        results = rebuild_adjusted(conn, [period])
                    for p, counts in results.items():
                        ui.write(
                            f"  adjusted[{p}]: deleted={counts['deleted']:,} "
                            f"inserted={counts['inserted']:,}"
                        )
                except Exception as exc:
                    ui.write(f"  adjusted rebuild skipped: {exc}")

            if auto_finalize and not dry_run:
                try:
                    res = warehouse.finalize_period(period, "ui", config)
                    ui.write(f"  finalized at {res['finalized_at']}")
                except Exception as exc:
                    ui.write(f"  finalize failed: {exc}")

            ui.update(label=("Dry run complete." if dry_run else
                             "Build completed."), state="complete")
        except Exception as exc:
            ui.update(label="Build failed", state="error")
            with st.expander("Exception detail", expanded=True):
                st.exception(exc)
            return

    if validate_after and not dry_run:
        st.info("Validation step queued — open **5. Validation** to view results.")


def render() -> None:
    ctx = page_setup()
    period = require_period()
    if not period:
        return

    section_title("4. Build Database & Run Reports",
                  lead=format_period_short(period))

    left, right = st.columns([3, 4])

    # ---------------- LEFT: Build Actions ------------------
    with left:
        section_title("Build Actions")

        st.text_input("Period", value=period, disabled=True,
                      key=f"br_period_display_{period}")

        run_btn = st.button(
            "Build / Rebuild Database",
            type="primary", use_container_width=True,
            key="br_build_btn",
        )

        dry_btn = st.button(
            "Preview Build (Dry Run)",
            type="secondary", use_container_width=True,
            disabled=not _supports_dry_run(),
            help=("Dry-run wraps the entire load in a rollback transaction."
                  if _supports_dry_run() else
                  "load_period does not accept dry_run on this version."),
            key="br_dryrun_btn",
        )

        full_refresh = st.checkbox(
            "Full Refresh (Delete & Rebuild)", value=True,
            key="br_full_refresh",
            help="Always on: load_period DELETEs the period before INSERT.",
            disabled=True,
        )
        validate_after = st.checkbox(
            "Validate After Build", value=True, key="br_validate_after")
        auto_finalize = st.checkbox(
            "Auto-finalize on success", value=False, key="br_auto_finalize")

        if run_btn:
            _execute_build(period, config=ctx["config"],
                           full_refresh=full_refresh,
                           validate_after=validate_after,
                           auto_finalize=auto_finalize, dry_run=False)
        elif dry_btn and _supports_dry_run():
            _execute_build(period, config=ctx["config"],
                           full_refresh=full_refresh,
                           validate_after=False,
                           auto_finalize=False, dry_run=True)

    # ---------------- RIGHT: Last Build Summary ------------
    with right:
        section_title("Last Build Summary")
        counts = _table_counts(period)
        c1, c2, c3 = st.columns(3)
        with c1:
            kpi_card("Revenue Rows",  compact_int(counts["revenue"]),
                     accent=True)
        with c2:
            kpi_card("Backlog Rows",  compact_int(counts["backlog"]))
        with c3:
            kpi_card("GL Rows",       compact_int(counts["gl"]))

        kpi_card("MissShip Rows (active)", compact_int(counts["misship"]))

        last = _last_build_row(period)
        c1, c2, c3 = st.columns(3)
        with c1:
            if last and last["started_at"] and last["ended_at"]:
                try:
                    a = last["started_at"]
                    b = last["ended_at"]
                    if hasattr(a, "isoformat"):
                        dur = (b - a).total_seconds()
                    else:
                        dur = (datetime.fromisoformat(str(b)[:19])
                               - datetime.fromisoformat(str(a)[:19])).total_seconds()
                    dur_str = f"{dur:.1f}s"
                except Exception:
                    dur_str = "—"
            else:
                dur_str = "—"
            kpi_card("Build Duration", dur_str)
        with c2:
            kpi_card("Run ID", (last["run_id"][:8] if last else "—"))
        with c3:
            kpi_card("Completed At",
                     str(last["ended_at"])[:19] if last and last["ended_at"]
                     else "—")

        st.caption("View History  →  open **8. Logs / Diagnostics** "
                   "for the full run history.")

    _render_build_log(period, _last_build_row(period))


render()
