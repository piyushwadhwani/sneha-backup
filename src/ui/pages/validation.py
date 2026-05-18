"""Page 5 — Validation.

Pure-read SQL checks against the warehouse. Results are classified into
PASS / WARN / FAIL by row count, and a per-check drill-down panel reveals
up to 50 failing rows with a one-click "Export all failures to .xlsx".
The check definitions live in `src.validation.checks` — this page is
chrome only.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import streamlit as st

from src import warehouse
from src.ui.components import (
    section_title,
)
from src.ui.services.page_helpers import (
    PROJECT_ROOT,
    page_setup,
    require_period,
)
from src.validation import (
    CHECKS,
    CheckResult,
    ValidationCheck,
    export_failing_rows,
    fetch_failing_rows,
    run_check,
)


_DRILL_LIMIT = 50


# ---------------------------------------------------------------------------
# Control totals (unchanged from prior page)
# ---------------------------------------------------------------------------

def _control_totals(conn, period: str) -> list[dict]:
    out: list[dict] = []
    src = conn.execute(
        "SELECT COALESCE(SUM(ext_inv_val), 0) FROM fact_revenue "
        " WHERE report_period = ?", [period],
    ).fetchone()[0]
    fin = conn.execute(
        "SELECT COALESCE(SUM(ext_inv_val), 0) FROM fact_revenue_adjusted "
        " WHERE report_period = ?", [period],
    ).fetchone()[0]
    variance = float(fin or 0) - float(src or 0)
    out.append({
        "Metric":        "Revenue (ext_inv_val)",
        "Source Total":  float(src or 0),
        "Adjustments":   variance,
        "Final Total":   float(fin or 0),
        "Variance":      variance,
        "Status":        "PASS",
    })
    src_gm = conn.execute(
        "SELECT COALESCE(SUM(ext_gm), 0) FROM fact_revenue WHERE report_period = ?",
        [period],
    ).fetchone()[0]
    fin_gm = conn.execute(
        "SELECT COALESCE(SUM(ext_gm), 0) FROM fact_revenue_adjusted "
        " WHERE report_period = ?", [period],
    ).fetchone()[0]
    var_gm = float(fin_gm or 0) - float(src_gm or 0)
    out.append({
        "Metric":        "Gross Margin (ext_gm)",
        "Source Total":  float(src_gm or 0),
        "Adjustments":   var_gm,
        "Final Total":   float(fin_gm or 0),
        "Variance":      var_gm,
        "Status":        "PASS",
    })
    return out


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

def _run_all(period: str) -> dict:
    with warehouse.connect(read_only=True) as conn:
        totals = _control_totals(conn, period)
        results = [run_check(conn, c, period) for c in CHECKS]
    return {
        "totals":       totals,
        "results":      results,
        "validated_at": datetime.now(),
    }


def _check_by_id(check_id: str) -> ValidationCheck | None:
    for c in CHECKS:
        if c.id == check_id:
            return c
    return None


# ---------------------------------------------------------------------------
# Render
# ---------------------------------------------------------------------------

def render() -> None:
    page_setup()
    period = require_period()
    if not period:
        return

    left_col, action_col = section_title("5. Validation", action=True)
    with action_col:
        run = st.button("Run All Validations", type="primary",
                        use_container_width=True, key="vl_run_btn")

    if "vl_results" not in st.session_state or run:
        try:
            st.session_state["vl_results"] = _run_all(period)
        except Exception as exc:
            st.error(f"Validation failed: {exc}")
            return
        # Reset drill selection when a fresh run lands.
        st.session_state.pop("vl_selected_check_id", None)

    snap = st.session_state["vl_results"]
    results: list[CheckResult] = snap["results"]

    # ----------------- Control totals -----------------
    section_title("Control Totals")
    st.dataframe(
        snap["totals"],
        use_container_width=True, hide_index=True,
        column_config={
            "Source Total": st.column_config.NumberColumn(format="$%.2f"),
            "Adjustments":  st.column_config.NumberColumn(format="$%.2f"),
            "Final Total":  st.column_config.NumberColumn(format="$%.2f"),
            "Variance":     st.column_config.NumberColumn(format="$%.2f"),
        },
    )

    # ----------------- Check list + summary -----------------
    left, right = st.columns([3, 2])

    with left:
        section_title("Validation Checks")
        st.caption(
            "Select a row to drill into the failing records (up to "
            f"{_DRILL_LIMIT} shown; use Export for the full set)."
        )
        rows = [
            {
                "Status":  r.result,
                "Check":   r.check.label,
                "Count":   r.count,
                "Detail":  r.detail,
                "_id":     r.check.id,
            }
            for r in results
        ]
        evt = st.dataframe(
            rows,
            use_container_width=True,
            hide_index=True,
            selection_mode="single-row",
            on_select="rerun",
            column_order=["Status", "Check", "Count", "Detail"],
            key="vl_check_table",
        )
        sel_idx = None
        try:
            sel = evt.selection.rows  # type: ignore[attr-defined]
            if sel:
                sel_idx = sel[0]
        except Exception:
            sel_idx = None
        selected_id = rows[sel_idx]["_id"] if sel_idx is not None else None

    with right:
        section_title("Summary")
        fails = [r for r in results if r.result == "FAIL"]
        warns = [r for r in results if r.result == "WARN"]
        passes = [r for r in results if r.result == "PASS"]

        if not fails and not warns:
            headline = "All Validations Passed"
            icon = "&#10003;"
        elif fails:
            headline = f"{len(fails)} failure(s)"
            icon = "&#9888;"
        else:
            headline = f"{len(warns)} warning(s)"
            icon = "&#9888;"
        st.html(
            '<div class="summary-card">'
            f'<div style="font-size:2rem;line-height:1">{icon}</div>'
            f'<div style="font-weight:700;font-size:1.05rem;margin-top:4px">'
            f'{headline}</div>'
            f'<div class="muted-caption" style="margin-top:6px">'
            f'Validated at {snap["validated_at"].strftime("%Y-%m-%d %H:%M:%S")}'
            f'</div>'
            '</div>'
        )
        c1, c2, c3 = st.columns(3)
        c1.metric("Pass", len(passes))
        c2.metric("Warn", len(warns))
        c3.metric("Fail", len(fails))

    # ----------------- Drill-down -----------------
    _render_drill(period, selected_id, results)


def _render_drill(
    period: str,
    selected_id: str | None,
    results: list[CheckResult],
) -> None:
    section_title("Failing Records")
    if not selected_id:
        st.caption("Select a check above to see its failing records.")
        return

    check = _check_by_id(selected_id)
    result = next((r for r in results if r.check.id == selected_id), None)
    if check is None or result is None:
        st.warning("Unknown check selected — try Run All Validations again.")
        return

    st.markdown(f"**{check.label}** — {result.detail}")

    if result.count == 0:
        st.success("No failing records for this check.")
        return

    if not check.drillable:
        st.info("This check does not expose row-level details.")
        return

    try:
        with warehouse.connect(read_only=True) as conn:
            df = fetch_failing_rows(conn, check, period, limit=_DRILL_LIMIT)
    except Exception as exc:
        st.error(f"Could not load failing records: {exc}")
        return

    shown = df.height
    if shown < result.count:
        st.caption(
            f"Showing first {shown:,} of {result.count:,} failing records. "
            "Use Export below for the full set."
        )
    else:
        st.caption(f"Showing all {shown:,} failing record(s).")
    st.dataframe(df, use_container_width=True, hide_index=True)

    # Export full failures
    out_dir = PROJECT_ROOT / "data" / "exports" / "validation"
    if st.button(
        "Export full failures to .xlsx",
        use_container_width=False,
        key=f"vl_export_{check.id}",
    ):
        try:
            with warehouse.connect(read_only=True) as conn:
                path = export_failing_rows(conn, check, period, out_dir)
        except Exception as exc:
            st.error(f"Export failed: {exc}")
            return
        rel = path.relative_to(PROJECT_ROOT) if path.is_absolute() else path
        st.success(f"Exported {result.count:,} row(s) to `{rel}`.")
        try:
            with open(path, "rb") as fh:
                st.download_button(
                    "Download exported file",
                    data=fh.read(),
                    file_name=path.name,
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    key=f"vl_dl_{check.id}",
                )
        except OSError as exc:
            st.warning(f"Could not stream file back: {exc}")


render()
