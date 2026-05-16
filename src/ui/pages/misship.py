"""MisShip Ledger page — manage deferred invoice entries."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import streamlit as st

from src.ui.components.status import danger_banner, section_header, warning_banner
from src.ui.components.tables import show_misship_table
from src.ui.services.misship_service import MisShipEntry, MisShipLedger, VALID_STATUSES

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent


def _get_ledger(config: dict[str, Any]) -> MisShipLedger:
    data_root = config.get("paths", {}).get("data_root", str(PROJECT_ROOT / "data"))
    return MisShipLedger(data_root)


def render(config: dict[str, Any]) -> None:
    section_header(
        "MisShip Ledger",
        "Track invoices shipped but not delivered — defer to a future reporting month.",
    )

    warning_banner(
        "<strong>Business rule:</strong> MisShip invoices are included in revenue "
        "only when <em>effective_inv_yyyymm</em> equals the reporting month. "
        "The original invoice month is always preserved."
    )

    month = config.get("month", "")
    yyyymm = month.replace("-", "") if month else ""
    ledger = _get_ledger(config)

    tab_view, tab_add, tab_edit, tab_import = st.tabs(
        ["View Ledger", "Add Entry", "Edit / Close", "Import Candidates"]
    )

    # ------------------------------------------------------------------ #
    # Tab 1: View
    # ------------------------------------------------------------------ #
    with tab_view:
        st.subheader("All MisShip Entries")
        show_closed = st.checkbox("Include closed entries", value=False)
        entries = ledger.load()
        if not entries:
            st.info("Ledger is empty. Use **Add Entry** or **Import Candidates** to begin.")
        else:
            show_misship_table(entries, include_closed=show_closed)

        if yyyymm:
            st.subheader(f"Active Entries Included in {month}")
            for_month = ledger.entries_for_month(yyyymm)
            if for_month:
                total = sum(e.amount for e in for_month)
                st.metric("Total MisShip Revenue", f"${total:,.2f}")
                show_misship_table(for_month, include_closed=False)
            else:
                st.info(f"No active MisShip entries effective for {month}.")

    # ------------------------------------------------------------------ #
    # Tab 2: Add
    # ------------------------------------------------------------------ #
    with tab_add:
        st.subheader("Add New MisShip Entry")

        with st.form("add_misship"):
            inv_num = st.text_input("Invoice Number *", placeholder="e.g. INV-2025-001234")
            customer = st.text_input("Customer")
            amount = st.number_input("Amount ($)", min_value=0.0, step=0.01, format="%.2f")

            c1, c2 = st.columns(2)
            orig_month = c1.text_input(
                "Original Invoice Month (YYYYMM) *",
                value=yyyymm,
                help="The month the invoice was originally billed.",
            )
            eff_month = c2.text_input(
                "Effective Invoice Month (YYYYMM) *",
                value=yyyymm,
                help="The reporting month this revenue should count toward. Must be >= original.",
            )

            reason = st.text_input("Reason", placeholder="e.g. Shipped late, customer not available")
            notes = st.text_area("Notes", height=80)

            submitted = st.form_submit_button("Add Entry", type="primary")

        if submitted:
            entry = MisShipEntry(
                invoice_number=inv_num.strip(),
                customer=customer.strip(),
                amount=amount,
                original_inv_yyyymm=orig_month.strip(),
                effective_inv_yyyymm=eff_month.strip(),
                reason=reason.strip(),
                notes=notes.strip(),
            )
            errors = ledger.add(entry)
            if errors:
                for e in errors:
                    st.error(e)
            else:
                st.success(f"Entry added for invoice {inv_num}.")
                st.rerun()

    # ------------------------------------------------------------------ #
    # Tab 3: Edit / Close
    # ------------------------------------------------------------------ #
    with tab_edit:
        st.subheader("Edit or Close an Entry")
        entries = ledger.load()
        active = [e for e in entries if e.status != "closed"]

        if not active:
            st.info("No active entries to edit.")
        else:
            options = {f"{e.invoice_number} — {e.customer} ({e.effective_inv_yyyymm})": e.row_id
                       for e in active}
            selected_label = st.selectbox("Select entry", list(options.keys()))
            row_id = options[selected_label]
            target = next(e for e in active if e.row_id == row_id)

            with st.form("edit_misship"):
                new_eff_month = st.text_input(
                    "Effective Month (YYYYMM)",
                    value=target.effective_inv_yyyymm,
                )
                new_status = st.selectbox(
                    "Status",
                    list(VALID_STATUSES),
                    index=list(VALID_STATUSES).index(target.status)
                    if target.status in VALID_STATUSES else 0,
                )
                new_reason = st.text_input("Reason", value=target.reason)
                new_notes = st.text_area("Notes", value=target.notes, height=80)
                new_amount = st.number_input("Amount ($)", value=float(target.amount),
                                             min_value=0.0, step=0.01, format="%.2f")

                save_btn = st.form_submit_button("Save Changes", type="primary")

            if save_btn:
                errors = ledger.update(row_id, {
                    "effective_inv_yyyymm": new_eff_month.strip(),
                    "status": new_status,
                    "reason": new_reason.strip(),
                    "notes": new_notes.strip(),
                    "amount": new_amount,
                })
                if errors:
                    for e in errors:
                        st.error(e)
                else:
                    st.success("Entry updated.")
                    st.rerun()

            st.divider()
            danger_banner("Danger zone — closing an entry removes it from future revenue calculations.")
            if st.button("Close this entry", type="secondary"):
                errors = ledger.deactivate(row_id, "closed")
                if errors:
                    for e in errors:
                        st.error(e)
                else:
                    st.success("Entry closed.")
                    st.rerun()

    # ------------------------------------------------------------------ #
    # Tab 4: Import candidates
    # ------------------------------------------------------------------ #
    with tab_import:
        st.subheader("Import Candidate Invoices")
        st.caption(
            "Upload a CSV with columns: invoice_number, customer, amount. "
            "Rows already in the ledger (by invoice_number) will be skipped."
        )

        uploaded = st.file_uploader("Upload CSV", type=["csv"])
        if uploaded:
            import csv, io
            content = uploaded.read().decode("utf-8", errors="replace")
            reader = csv.DictReader(io.StringIO(content))
            candidates = list(reader)
            st.info(f"Found {len(candidates)} row(s) in file.")

            c1, c2 = st.columns(2)
            orig_m = c1.text_input("Original Invoice Month (YYYYMM)", value=yyyymm, key="imp_orig")
            eff_m = c2.text_input("Effective Invoice Month (YYYYMM)", value=yyyymm, key="imp_eff")

            if st.button("Import", type="primary"):
                added, skipped, errs = ledger.import_candidates(candidates, orig_m, eff_m)
                st.success(f"Imported {added} new entry(ies). {skipped} skipped.")
                if errs:
                    for e in errs:
                        st.error(e)
                if added > 0:
                    st.rerun()
