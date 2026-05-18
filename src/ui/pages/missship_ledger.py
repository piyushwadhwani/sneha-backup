"""Page 3 — MissShip Ledger.

Read-only view of the cross-month ledger filtered to rows whose origin or
deferred-to period equals the selected period. Edit / Delete are stubbed —
backend write paths are out of scope for Phase 6.

Import: an xlsx with columns INVOICE_NUMBER / EFFECTIVE_MONTH / DOMAIN /
ORIGINAL_MONTH / REASON / NOTES can be uploaded for the selected period.
The rows replace any existing ledger entries whose source_month_yyyymm
matches the selected period (same upsert contract used by load_period).
"""
from __future__ import annotations

import uuid
from pathlib import Path

import polars as pl
import streamlit as st

from src import warehouse
from src.run_sqlmesh import _misship_df_to_ledger_rows
from src.ui.components import (
    compact_money,
    format_period_short,
    kpi_card,
    section_title,
    status_pill,
)
from src.ui.services.page_helpers import (
    page_setup,
    require_period,
)


def _read_ledger(period: str):
    with warehouse.connect(read_only=True) as conn:
        df = conn.execute(
            "SELECT report_period, invoice_number, domain, original_inv_yyyymm, "
            "       effective_inv_yyyymm, origin_period, deferred_to_period, "
            "       reason, notes "
            "  FROM fact_misship_ledger "
            " WHERE origin_period = ? OR deferred_to_period = ? "
            " ORDER BY origin_period, invoice_number",
            [period, period],
        ).pl()
    return df


def _ledger_impact(period: str) -> dict:
    """Compute deferred-in / deferred-out dollar amounts."""
    with warehouse.connect(read_only=True) as conn:
        # Sum of revenue tied to misship invoices that moved OUT of this period
        out_total = conn.execute(
            "SELECT COALESCE(SUM(r.ext_inv_val), 0) "
            "  FROM fact_misship_ledger l "
            "  JOIN fact_revenue r "
            "    ON r.invoice_number = l.invoice_number "
            "   AND r.report_period  = l.origin_period "
            " WHERE l.origin_period = ?",
            [period],
        ).fetchone()[0]
        in_total = conn.execute(
            "SELECT COALESCE(SUM(r.ext_inv_val), 0) "
            "  FROM fact_misship_ledger l "
            "  JOIN fact_revenue r "
            "    ON r.invoice_number = l.invoice_number "
            "   AND r.report_period  = l.origin_period "
            " WHERE l.deferred_to_period = ?",
            [period],
        ).fetchone()[0]
    return {"out_total": float(out_total or 0.0),
            "in_total":  float(in_total or 0.0)}


# ---------------------------------------------------------------------------
# Import flow
# ---------------------------------------------------------------------------

def _parse_misship_xlsx(file_bytes: bytes, period: str) -> tuple[pl.DataFrame, pl.DataFrame]:
    """Parse the uploaded xlsx and return (raw_df, ledger_df).

    Reuses the same converter the load pipeline uses, so the import
    contract matches a full load_period exactly.
    """
    import io

    raw_df = pl.read_excel(io.BytesIO(file_bytes))
    run_id = f"misship-import-{uuid.uuid4().hex[:12]}"
    ledger_df = _misship_df_to_ledger_rows(raw_df, period, run_id)
    return raw_df, ledger_df


def _upsert_ledger_rows(period: str, ledger_df: pl.DataFrame) -> dict:
    """Replace fact_misship_ledger rows for `period` with `ledger_df`.

    Raises ValueError if the period is FINAL.
    Returns a small stats dict.
    """
    period_yyyymm = period.replace("-", "")
    with warehouse.connect() as conn:
        warehouse.init_schema(conn)
        warehouse.assert_writable(conn, period)

        before = conn.execute(
            "SELECT COUNT(*) FROM fact_misship_ledger WHERE source_month_yyyymm = ?",
            [period_yyyymm],
        ).fetchone()[0]

        conn.execute("BEGIN TRANSACTION")
        try:
            conn.execute(
                "DELETE FROM fact_misship_ledger WHERE source_month_yyyymm = ?",
                [period_yyyymm],
            )
            if not ledger_df.is_empty():
                conn.register("v_misship_import", ledger_df)
                conn.execute(
                    "INSERT INTO fact_misship_ledger SELECT * FROM v_misship_import"
                )
                conn.unregister("v_misship_import")
            after = conn.execute(
                "SELECT COUNT(*) FROM fact_misship_ledger WHERE source_month_yyyymm = ?",
                [period_yyyymm],
            ).fetchone()[0]
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    return {"replaced": int(before), "inserted": int(after)}


def _run_misship_import(period: str, file_bytes: bytes, file_name: str) -> None:
    """Execute the import under an st.status spinner."""
    with st.status(f"Importing {file_name} …", expanded=True) as status:
        try:
            st.write("Parsing workbook …")
            _, ledger_df = _parse_misship_xlsx(file_bytes, period)
            st.write(f"Parsed {ledger_df.height:,} ledger row(s).")

            st.write(f"Replacing existing rows for {period} …")
            stats = _upsert_ledger_rows(period, ledger_df)
        except ValueError as exc:
            status.update(label="Import refused", state="error")
            st.error(str(exc))
            return
        except Exception as exc:
            status.update(label="Import failed", state="error")
            st.error(f"Import failed: {exc}")
            return

        status.update(
            label=f"Imported {stats['inserted']:,} row(s) "
                  f"(replaced {stats['replaced']:,}).",
            state="complete",
        )
    st.toast(f"Imported {stats['inserted']:,} misship row(s).", icon="✅")
    st.caption(
        "Adjusted facts have **not** been rebuilt. Re-run the pipeline from "
        "**Build & Run** to refresh `fact_revenue_adjusted` for the affected "
        "periods."
    )


@st.dialog("Import MissShip ledger")
def _missship_import_dialog(period: str) -> None:
    st.caption(
        f"Upload a misship workbook for **{period}**. Existing ledger rows "
        f"whose `source_month_yyyymm` is `{period.replace('-', '')}` will be "
        "replaced."
    )
    st.markdown(
        "**Expected columns** (case / trailing-space insensitive): "
        "`INVOICE_NUMBER`, `EFFECTIVE_MONTH`, `DOMAIN`, `ORIGINAL_MONTH`, "
        "`REASON`, `NOTES`."
    )

    uploaded = st.file_uploader(
        "misship.xlsx",
        type=["xlsx"],
        accept_multiple_files=False,
        key=f"ms_import_uploader_{period}",
    )

    preview_df: pl.DataFrame | None = None
    parse_error: str | None = None
    if uploaded is not None:
        try:
            _, preview_df = _parse_misship_xlsx(uploaded.getvalue(), period)
        except Exception as exc:
            parse_error = f"Could not parse workbook: {exc}"

    if parse_error:
        st.error(parse_error)
    elif preview_df is not None:
        if preview_df.is_empty():
            st.warning(
                "Workbook parsed, but no rows resolved to a non-empty "
                "invoice_number. Check the column headers."
            )
        else:
            st.caption(f"Preview — first 10 of {preview_df.height:,} row(s):")
            st.dataframe(
                preview_df.select([
                    "invoice_number", "domain",
                    "original_inv_yyyymm", "effective_inv_yyyymm",
                    "reason", "notes",
                ]).head(10),
                use_container_width=True,
                hide_index=True,
            )

    col_go, col_cancel = st.columns(2)
    can_import = preview_df is not None and not preview_df.is_empty() and parse_error is None
    with col_go:
        if st.button(
            "Import",
            type="primary",
            disabled=not can_import,
            use_container_width=True,
            key=f"ms_import_go_{period}",
        ):
            st.session_state["__pending_misship_import__"] = {
                "period":     period,
                "file_bytes": uploaded.getvalue(),
                "file_name":  uploaded.name,
            }
            st.rerun()
    with col_cancel:
        if st.button(
            "Cancel",
            use_container_width=True,
            key=f"ms_import_cancel_{period}",
        ):
            st.rerun()


def render() -> None:
    page_setup()
    period = require_period()
    if not period:
        return

    left_col, action_col = section_title("3. MissShip Ledger", action=True)
    with action_col:
        if st.button("Import", use_container_width=True,
                     type="primary", key="ms_imp_btn",
                     help="Upload a misship.xlsx for this period and "
                          "replace its existing ledger rows."):
            _missship_import_dialog(period)

    # Drain a deferred import committed by the dialog. Two-phase like the
    # QAD download flow: the first render after the dialog closes lets the
    # modal actually disappear before we run any blocking work.
    pending = st.session_state.get("__pending_misship_import__")
    if pending and pending.get("period") == period:
        if not st.session_state.get("__misship_import_armed__"):
            st.session_state["__misship_import_armed__"] = True
            st.rerun()
        st.session_state.pop("__misship_import_armed__", None)
        st.session_state.pop("__pending_misship_import__", None)
        _run_misship_import(period, pending["file_bytes"], pending["file_name"])

    section_title(f"Active Ledger — {format_period_short(period)}")
    try:
        df = _read_ledger(period)
    except Exception as exc:
        st.error(f"Could not read ledger: {exc}")
        return

    if df.is_empty():
        st.info("No misship rows touch this period.")
    else:
        display = [
            {
                "MS ID":             f"{r['invoice_number']}-{r['origin_period']}",
                "Invoice":           r["invoice_number"],
                "Domain":            r["domain"],
                "Original Inv Month": r["original_inv_yyyymm"],
                "Deferred To":       r["deferred_to_period"],
                "Origin Period":     r["origin_period"],
                "Reason":            r["reason"],
            }
            for r in df.iter_rows(named=True)
        ]
        df_event = st.dataframe(
            display, use_container_width=True, hide_index=True,
            selection_mode="single-row", on_select="rerun",
            key="ms_ledger_table",
        )
        # Selection detail
        chosen_idx = None
        try:
            sel = df_event.selection.rows  # type: ignore[attr-defined]
            if sel:
                chosen_idx = sel[0]
        except Exception:
            chosen_idx = None

        if chosen_idx is not None:
            row = df.row(chosen_idx, named=True)
            section_title(f"Selected: {row['invoice_number']}")
            import html as _h
            rows_pairs = [
                ("Invoice",           row["invoice_number"]),
                ("Domain",            row["domain"]),
                ("Original Period",   row["original_inv_yyyymm"]),
                ("Effective Period",  row["effective_inv_yyyymm"]),
                ("Origin Period",     row["origin_period"]),
                ("Deferred To",       row["deferred_to_period"]),
                ("Reason",            row["reason"] or "—"),
                ("Notes",             row["notes"] or "—"),
            ]
            grid = "".join(
                f'<div class="detail-grid__k">{_h.escape(str(k))}</div>'
                f'<div class="detail-grid__v">{_h.escape(str(v))}</div>'
                for k, v in rows_pairs
            )
            st.html(f'<div class="detail-grid">{grid}</div>')

            c1, c2 = st.columns(2)
            with c1:
                if st.button("Edit ledger row", use_container_width=True,
                             key="ms_edit_btn"):
                    st.toast("Editing the ledger is coming soon.", icon="✎")
            with c2:
                if st.button("Delete ledger row", use_container_width=True,
                             key="ms_del_btn"):
                    st.toast("Deleting from the ledger is coming soon.", icon="🗑")

    section_title("Impact Preview")
    try:
        impact = _ledger_impact(period)
    except Exception as exc:
        st.warning(f"Could not compute impact: {exc}")
        return

    c1, c2 = st.columns(2)
    with c1:
        kpi_card("Deferred OUT of this period",
                 compact_money(impact["out_total"]),
                 accent=True)
    with c2:
        kpi_card("Deferred INTO this period",
                 compact_money(impact["in_total"]))


render()
