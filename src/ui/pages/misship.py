"""MisShip Ledger page — manage deferred invoice entries."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import streamlit as st

from src.ui.components.status import danger_banner, section_header, warning_banner
from src.ui.components.tables import show_misship_table
from src.ui.services.misship_service import MisShipEntry, MisShipLedger, VALID_STATUSES

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent

# Known revenue domains — used as dropdown options on the Add Entry form.
# The blank choice means "match any domain for this invoice" (the ledger join
# treats NULL domain as a wildcard).
KNOWN_DOMAINS = ["", "HSIOUSA", "HSIOCHN", "HSIOCFC", "HSIOCAN"]


def _candidate_parquet_paths(config: dict[str, Any]) -> list[Path]:
    """Return mart_sqldb_original parquets to scan for invoice lookups:
    current curated dir (if any) + all finalized monthly snapshots."""
    paths_cfg = config.get("paths", {}) or {}
    data_root = Path(paths_cfg.get("data_root", str(PROJECT_ROOT / "data")))

    found: list[Path] = []

    # Finalized monthly snapshots
    finalized_root = Path(paths_cfg.get("finalized_root", data_root / "finalized"))
    if finalized_root.is_dir():
        for parquet in finalized_root.glob("*/*/mart_sqldb_original.parquet"):
            found.append(parquet)
        # Fall back to legacy filename for months finalized before the rename.
        for legacy in finalized_root.glob("*/*/mart_sqldb.parquet"):
            sibling = legacy.parent / "mart_sqldb_original.parquet"
            if not sibling.is_file():
                found.append(legacy)

    # Current curated output (latest version per month) — only if pipeline has run
    curated_root = Path(paths_cfg.get("curated_root", data_root / "curated"))
    if curated_root.is_dir():
        for parquet in curated_root.glob("*/*/v*/mart_sqldb_original.parquet"):
            found.append(parquet)
        for legacy in curated_root.glob("*/*/v*/mart_sqldb.parquet"):
            sibling = legacy.parent / "mart_sqldb_original.parquet"
            if not sibling.is_file():
                found.append(legacy)

    return found


def _build_domain_lookup(config: dict[str, Any]):
    """Return a callable invoice_number -> list of (domain, yyyymm) tuples
    by scanning available mart_sqldb_original parquets via DuckDB.

    Returns None when no parquets are available (in which case CSV import
    will require DOMAIN to be present in the upload)."""
    paths = _candidate_parquet_paths(config)
    if not paths:
        return None

    import duckdb

    posix_paths = [str(p.resolve()).replace("\\", "/") for p in paths]

    def lookup(invoice_number: str) -> list[tuple[str, str]]:
        if not invoice_number:
            return []
        con = duckdb.connect()
        try:
            paths_sql = "[" + ", ".join(f"'{p}'" for p in posix_paths) + "]"
            rows = con.execute(
                f"""
                SELECT DISTINCT
                  UPPER(TRIM(CAST(domain AS VARCHAR))) AS domain,
                  CAST(inv_yyyymm AS VARCHAR)         AS inv_yyyymm
                FROM read_parquet({paths_sql}, union_by_name=true)
                WHERE UPPER(TRIM(CAST(invoice_number AS VARCHAR))) = ?
                """,
                [invoice_number.strip().upper()],
            ).fetchall()
        finally:
            con.close()

        out: list[tuple[str, str]] = []
        for dom, ym in rows:
            ym_str = str(ym) if ym is not None else ""
            if len(ym_str) == 6 and ym_str.isdigit():
                ym_str = f"{ym_str[:4]}-{ym_str[4:]}"
            out.append((dom or "", ym_str))
        return out

    return lookup


def _get_ledger(config: dict[str, Any]) -> MisShipLedger:
    data_root = config.get("paths", {}).get("data_root", str(PROJECT_ROOT / "data"))
    return MisShipLedger(data_root, domain_lookup=_build_domain_lookup(config))


def render(config: dict[str, Any]) -> None:
    section_header(
        "MisShip Ledger",
        "Track invoices shipped but not delivered — defer to a future reporting month.",
    )

    warning_banner(
        "<strong>Business rule:</strong> MisShip invoices are counted in revenue "
        "for their <em>effective_inv_yyyymm</em>. The original invoice month is "
        "always preserved as <code>original_inv_yyyymm</code>. Cost and revenue "
        "both shift to the effective month — cost values are computed against the "
        "original-month item-cost snapshot and travel with the row."
    )

    month = config.get("month", "")
    yyyymm = month if month and "-" in month else (
        f"{month[:4]}-{month[4:]}" if len(month) == 6 and month.isdigit() else ""
    )
    ledger = _get_ledger(config)

    tab_view, tab_add, tab_edit, tab_import = st.tabs(
        ["View Ledger", "Add Entry", "Edit / Close", "Import CSV"]
    )

    # ------------------------------------------------------------------ #
    # Tab 1: View
    # ------------------------------------------------------------------ #
    with tab_view:
        st.subheader("All MisShip Entries")
        show_closed = st.checkbox("Include closed entries", value=False)
        entries = ledger.load()
        if not entries:
            st.info("Ledger is empty. Use **Add Entry** or **Import CSV** to begin.")
        else:
            show_misship_table(entries, include_closed=show_closed)

        if yyyymm:
            st.subheader(f"Active Entries Effective in {yyyymm}")
            for_month = ledger.entries_for_month(yyyymm)
            if for_month:
                total = sum(e.amount for e in for_month)
                st.metric("Total MisShip Revenue (info)", f"${total:,.2f}")
                show_misship_table(for_month, include_closed=False)
            else:
                st.info(f"No active MisShip entries effective for {yyyymm}.")

    # ------------------------------------------------------------------ #
    # Tab 2: Add
    # ------------------------------------------------------------------ #
    with tab_add:
        st.subheader("Add New MisShip Entry")

        with st.form("add_misship"):
            inv_num = st.text_input("Invoice Number *", placeholder="e.g. INV-2025-001234")
            c_dom, c_cust = st.columns([1, 2])
            dom_idx = 0
            domain = c_dom.selectbox(
                "Domain",
                KNOWN_DOMAINS,
                index=dom_idx,
                help="Leave blank to match any domain for this invoice. "
                     "Required when the invoice number is not globally unique.",
            )
            customer = c_cust.text_input("Customer")
            amount = st.number_input("Amount ($)", min_value=0.0, step=0.01, format="%.2f")

            c1, c2 = st.columns(2)
            orig_month = c1.text_input(
                "Original Invoice Month (YYYY-MM) *",
                value=yyyymm,
                help="The month the invoice was originally billed (QAD source month).",
            )
            eff_month = c2.text_input(
                "Effective Invoice Month (YYYY-MM) *",
                value=yyyymm,
                help="The reporting month this revenue should count toward. Must be >= original.",
            )

            reason = st.text_input("Reason", placeholder="e.g. Shipped late, customer not available")
            notes = st.text_area("Notes", height=80)

            submitted = st.form_submit_button("Add Entry", type="primary")

        if submitted:
            entry = MisShipEntry(
                invoice_number=inv_num.strip(),
                domain=domain.strip(),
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
            options = {
                f"{e.invoice_number} [{e.domain or 'any'}] — {e.customer} ({e.effective_inv_yyyymm})": e.row_id
                for e in active
            }
            selected_label = st.selectbox("Select entry", list(options.keys()))
            row_id = options[selected_label]
            target = next(e for e in active if e.row_id == row_id)

            with st.form("edit_misship"):
                new_eff_month = st.text_input(
                    "Effective Month (YYYY-MM)",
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
    # Tab 4: Import CSV
    # ------------------------------------------------------------------ #
    with tab_import:
        st.subheader("Import Mis-Ship Invoices from CSV")
        st.caption(
            "Upload a CSV with header row containing columns: "
            "**INVOICE_NUMBER**, **EFFECTIVE_MONTH** (YYYY-MM), **DOMAIN** (optional). "
            "Original month is auto-resolved from the revenue data. "
            "Rows already in the ledger (by invoice + domain) are skipped silently. "
            "If DOMAIN is blank but the invoice exists in multiple domains, the row "
            "is flagged and skipped — re-upload it with DOMAIN filled in."
        )

        with st.expander("CSV format example"):
            st.code(
                "INVOICE_NUMBER,EFFECTIVE_MONTH,DOMAIN\n"
                "INV001,2026-05,HSIOUSA\n"
                "INV002,2026-06,\n"
                "INV003,2026-05,HSIOCHN\n",
                language="csv",
            )

        uploaded = st.file_uploader("Upload CSV", type=["csv"], key="misship_csv_upload")
        if uploaded:
            content = uploaded.read()
            if st.button("Import", type="primary"):
                result = ledger.import_csv(content)
                if result.added:
                    st.success(
                        f"Imported {result.added} new entry(ies). "
                        f"{result.skipped} skipped."
                    )
                else:
                    st.info(f"Imported 0 entries. {result.skipped} skipped.")

                if result.multi_domain_invoices:
                    st.warning(
                        "Some invoices exist in multiple domains and need DOMAIN "
                        "specified in the CSV:"
                    )
                    st.dataframe(
                        [
                            {"Invoice": inv, "Domains": ", ".join(doms)}
                            for inv, doms in result.multi_domain_invoices
                        ],
                        use_container_width=True,
                        hide_index=True,
                    )

                if result.errors:
                    with st.expander(f"{len(result.errors)} validation issue(s)"):
                        for e in result.errors:
                            st.error(e)

                if result.added > 0:
                    st.rerun()
