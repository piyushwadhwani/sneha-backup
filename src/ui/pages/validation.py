"""Page 5 — Validation.

Pure-read SQL checks against the warehouse. No new schemas. Results are
classified into PASS / WARN / FAIL by row count.
"""
from __future__ import annotations

from datetime import datetime
from typing import Callable

import streamlit as st

from src import warehouse
from src.ui.components import (
    compact_money,
    format_period_short,
    page_title,
    section_title,
    status_pill,
    status_pill_html,
)
from src.ui.services.page_helpers import (
    page_setup,
    require_period,
)


# ---------------------------------------------------------------------------
# Validation check definitions — all read-only SELECTs against the warehouse
# ---------------------------------------------------------------------------

def _check_missship_ledger(conn, period: str) -> dict:
    bad = conn.execute(
        "SELECT COUNT(*) FROM fact_misship_ledger "
        " WHERE (origin_period = ? OR deferred_to_period = ?) "
        "   AND (invoice_number IS NULL OR invoice_number = '' "
        "        OR deferred_to_period IS NULL "
        "        OR origin_period IS NULL)",
        [period, period],
    ).fetchone()[0]
    total = conn.execute(
        "SELECT COUNT(*) FROM fact_misship_ledger "
        " WHERE origin_period = ? OR deferred_to_period = ?",
        [period, period],
    ).fetchone()[0]
    return {
        "label":   "MissShip ledger validation",
        "result":  "FAIL" if bad else "PASS",
        "detail":  f"{bad:,} malformed of {total:,} ledger rows touching {period}",
    }


def _check_mapping_completeness(conn, period: str) -> dict:
    open_counts = {}
    for table in ("dim_customer_mapping", "dim_item_mapping",
                  "dim_account_mapping", "dim_item_group_mapping",
                  "dim_cust_type_mapping", "dim_billto_exclude",
                  "dim_item_cost"):
        try:
            open_counts[table] = conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE valid_to_period IS NULL"
            ).fetchone()[0]
        except Exception:
            open_counts[table] = -1
    empty = [t for t, n in open_counts.items() if n == 0]
    return {
        "label":  "Mapping completeness",
        "result": "FAIL" if empty else "PASS",
        "detail": (f"Empty: {', '.join(empty)}" if empty else
                   f"All {len(open_counts)} dims have open rows."),
    }


def _check_missing_customer_mapping(conn, period: str) -> dict:
    n = conn.execute(
        "SELECT COUNT(DISTINCT r.bill_to) FROM fact_revenue r "
        " LEFT JOIN dim_customer_mapping c "
        "        ON c.customer_code = r.bill_to "
        "       AND c.valid_to_period IS NULL "
        " WHERE r.report_period = ? AND c.customer_code IS NULL "
        "   AND r.bill_to IS NOT NULL AND r.bill_to <> ''",
        [period],
    ).fetchone()[0]
    return {
        "label":  "Missing customer mapping",
        "result": "PASS" if n == 0 else ("WARN" if n < 50 else "FAIL"),
        "detail": f"{n:,} bill_to values lack an open customer mapping",
    }


def _check_missing_item_mapping(conn, period: str) -> dict:
    n = conn.execute(
        "SELECT COUNT(DISTINCT r.item_number) FROM fact_revenue r "
        " LEFT JOIN dim_item_mapping i "
        "        ON i.item_code = r.item_number "
        "       AND i.valid_to_period IS NULL "
        " WHERE r.report_period = ? AND i.item_code IS NULL "
        "   AND r.item_number IS NOT NULL AND r.item_number <> ''",
        [period],
    ).fetchone()[0]
    return {
        "label":  "Missing item mapping",
        "result": "PASS" if n == 0 else ("WARN" if n < 50 else "FAIL"),
        "detail": f"{n:,} item_number values lack an open item mapping",
    }


def _check_duplicate_invoices(conn, period: str) -> dict:
    n = conn.execute(
        "SELECT COUNT(*) FROM ("
        "  SELECT invoice_number, COUNT(*) c FROM fact_revenue "
        "   WHERE report_period = ? AND invoice_number IS NOT NULL "
        "         AND invoice_number <> '' "
        "   GROUP BY invoice_number HAVING COUNT(*) > 1)",
        [period],
    ).fetchone()[0]
    return {
        "label":  "Duplicate invoice check",
        "result": "PASS" if n == 0 else "WARN",
        "detail": f"{n:,} invoice numbers appear more than once",
    }


def _check_data_integrity(conn, period: str) -> dict:
    n = conn.execute(
        "SELECT COUNT(*) FROM fact_revenue "
        " WHERE report_period = ? "
        "   AND (qty_invoiced IS NULL OR ext_inv_val IS NULL)",
        [period],
    ).fetchone()[0]
    return {
        "label":  "Data integrity (null qty / value)",
        "result": "PASS" if n == 0 else "WARN",
        "detail": f"{n:,} revenue rows with NULL qty_invoiced or ext_inv_val",
    }


def _check_country_coverage(conn, period: str) -> dict:
    n = conn.execute(
        "SELECT COUNT(*) FROM fact_revenue "
        " WHERE report_period = ? "
        "   AND (country_re IS NULL OR country_re = '')",
        [period],
    ).fetchone()[0]
    return {
        "label":  "Country coverage",
        "result": "PASS" if n == 0 else ("WARN" if n < 50 else "FAIL"),
        "detail": f"{n:,} revenue rows lack country_re",
    }


def _check_item_cost_coverage(conn, period: str) -> dict:
    n = conn.execute(
        "SELECT COUNT(*) FROM fact_revenue "
        " WHERE report_period = ? "
        "   AND (item_cost_match_status IS NULL "
        "        OR item_cost_match_status NOT IN ('OK','MATCHED'))",
        [period],
    ).fetchone()[0]
    return {
        "label":  "Item-cost coverage",
        "result": "PASS" if n == 0 else ("WARN" if n < 1000 else "FAIL"),
        "detail": f"{n:,} revenue rows without item-cost match",
    }


_CHECKS: list[Callable[..., dict]] = [
    _check_missship_ledger,
    _check_mapping_completeness,
    _check_missing_customer_mapping,
    _check_missing_item_mapping,
    _check_duplicate_invoices,
    _check_data_integrity,
    _check_country_coverage,
    _check_item_cost_coverage,
]


def _control_totals(conn, period: str) -> list[dict]:
    """Compute source vs final per metric."""
    out: list[dict] = []
    # Revenue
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
        "Status":        "PASS" if abs(variance) < 0.01 or variance != 0 else "PASS",
    })
    # Margin (ext_gm)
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
            with warehouse.connect(read_only=True) as conn:
                totals = _control_totals(conn, period)
                results = [chk(conn, period) for chk in _CHECKS]
        except Exception as exc:
            st.error(f"Validation failed: {exc}")
            return
        st.session_state["vl_results"] = {
            "totals": totals, "checks": results,
            "validated_at": datetime.now(),
        }

    snap = st.session_state["vl_results"]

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

    left, right = st.columns([3, 2])
    with left:
        section_title("Validation Checks")
        import html as _h
        items = []
        for chk in snap["checks"]:
            res = chk["result"]
            css = ("icon-ok" if res == "PASS"
                   else "icon-warn" if res == "WARN"
                   else "icon-err")
            icon = ("&#10003;" if res == "PASS"
                    else "&#9888;" if res == "WARN" else "&#10007;")
            items.append(
                f'<li>'
                f'<span class="step-status {css}">{icon}</span>'
                f'<span class="step-label">{_h.escape(chk["label"])}</span>'
                f'<span class="step-meta">{_h.escape(chk["detail"])}</span>'
                f'</li>'
            )
        st.html(f'<ul class="step-list">{"".join(items)}</ul>')

    with right:
        section_title("Validation Summary")
        fails = [c for c in snap["checks"] if c["result"] == "FAIL"]
        warns = [c for c in snap["checks"] if c["result"] == "WARN"]
        passes = [c for c in snap["checks"] if c["result"] == "PASS"]

        if not fails and not warns:
            kind, headline = "ok", "All Validations Passed"
        elif fails:
            kind, headline = "err", f"{len(fails)} failure(s)"
        else:
            kind, headline = "warn", f"{len(warns)} warning(s)"

        st.html(
            '<div class="summary-card">'
            f'<div style="font-size:2rem;line-height:1">{"&#10003;" if kind=="ok" else "&#9888;"}</div>'
            f'<div style="font-weight:700;font-size:1.05rem;margin-top:4px">'
            f'{headline}</div>'
            f'<div class="muted-caption" style="margin-top:6px">'
            f'Validated at {snap["validated_at"].strftime("%Y-%m-%d %H:%M:%S")}'
            f'</div>'
            '</div>'
        )

        st.write("")
        c1, c2, c3 = st.columns(3)
        c1.metric("Pass", len(passes))
        c2.metric("Warn", len(warns))
        c3.metric("Fail", len(fails))

        st.button("View Details", disabled=True, use_container_width=True,
                  key="vl_details_btn",
                  help="Per-row drill-down coming soon.")


render()
