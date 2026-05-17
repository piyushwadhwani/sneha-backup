"""MisShip Ledger page — view the curated master + upload a monthly xlsx.

Edits and per-row close/status changes are intentionally NOT supported here.
Adjustments are made by re-uploading a corrected misship.xlsx for the affected
month and rerunning the pipeline.  See src/ui/services/misship_service.py for
the data model.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import streamlit as st

from src.ui.components.status import section_header, warning_banner
from src.ui.services.misship_service import (
    MASTER_PARQUET_RELPATH,
    MISSHIP_RAW_FILENAME,
    enrich_with_revenue,
    load_master_ledger,
    read_misship_xlsx,
    save_uploaded_misship,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent

_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


# -------------------------------------------------------------------------
# Path helpers
# -------------------------------------------------------------------------

def _data_root(config: dict[str, Any]) -> Path:
    return Path(config.get("paths", {}).get("data_root", str(PROJECT_ROOT / "data")))


def _master_parquet_path(config: dict[str, Any]) -> Path:
    misship_cfg = config.get("misship", {}) or {}
    override = misship_cfg.get("ledger_path")
    if override:
        return Path(override)
    return _data_root(config) / "curated" / "misship_ledger.parquet"


def _candidate_revenue_parquets(config: dict[str, Any]) -> list[Path]:
    """All mart_sqldb_original parquets (curated current + all finalized months)."""
    paths_cfg = config.get("paths", {}) or {}
    data_root = _data_root(config)

    found: list[Path] = []
    finalized_root = Path(paths_cfg.get("finalized_root", data_root / "finalized"))
    if finalized_root.is_dir():
        for parquet in finalized_root.glob("*/*/mart_sqldb_original.parquet"):
            found.append(parquet)
        for legacy in finalized_root.glob("*/*/mart_sqldb.parquet"):
            sibling = legacy.parent / "mart_sqldb_original.parquet"
            if not sibling.is_file():
                found.append(legacy)

    curated_root = Path(paths_cfg.get("curated_root", data_root / "curated"))
    if curated_root.is_dir():
        for parquet in curated_root.glob("*/*/v*/mart_sqldb_original.parquet"):
            found.append(parquet)
        for legacy in curated_root.glob("*/*/v*/mart_sqldb.parquet"):
            sibling = legacy.parent / "mart_sqldb_original.parquet"
            if not sibling.is_file():
                found.append(legacy)

    return found


def _build_revenue_lookup(config: dict[str, Any]):
    """Return (lookup_fn, available_months_set).

    lookup_fn(invoice, domain, original_yyyymm) -> dict|None with
      {'amount': float, 'customer': str}

    available_months_set is the set of YYYYMM strings for which any revenue
    data is present — used by the UI to highlight rows whose effective_month
    has no curated revenue yet.
    """
    paths = _candidate_revenue_parquets(config)
    if not paths:
        return (lambda inv, dom, orig: None), set()

    import duckdb

    posix_paths = [str(p.resolve()).replace("\\", "/") for p in paths]
    paths_sql = "[" + ", ".join(f"'{p}'" for p in posix_paths) + "]"

    con = duckdb.connect()
    try:
        months = {
            str(r[0])
            for r in con.execute(
                f"SELECT DISTINCT CAST(inv_yyyymm AS VARCHAR) FROM "
                f"read_parquet({paths_sql}, union_by_name=true)"
            ).fetchall()
            if r[0] is not None
        }
        normalised_months = set()
        for m in months:
            m_str = str(m)
            if len(m_str) == 6 and m_str.isdigit():
                normalised_months.add(m_str)
            elif _MONTH_RE.match(m_str):
                normalised_months.add(m_str.replace("-", ""))
    finally:
        con.close()

    def lookup(invoice: str, domain: str, original_yyyymm: str) -> dict[str, Any] | None:
        if not invoice or not original_yyyymm:
            return None
        yyyymm_plain = original_yyyymm.replace("-", "")
        con = duckdb.connect()
        try:
            sql = f"""
              SELECT
                ANY_VALUE(customer_name) AS customer_name,
                SUM(TRY_CAST(ext_inv_val AS DOUBLE)) AS amount
              FROM read_parquet({paths_sql}, union_by_name=true)
              WHERE UPPER(TRIM(CAST(invoice_number AS VARCHAR))) = ?
                AND REPLACE(CAST(inv_yyyymm AS VARCHAR), '-', '') = ?
                {"AND UPPER(TRIM(CAST(domain AS VARCHAR))) = ?" if domain else ""}
            """
            params = [invoice, yyyymm_plain]
            if domain:
                params.append(domain)
            row = con.execute(sql, params).fetchone()
        finally:
            con.close()

        if not row or row[1] is None:
            return None
        return {"customer": row[0] or "", "amount": float(row[1] or 0)}

    return lookup, normalised_months


# -------------------------------------------------------------------------
# Rendering
# -------------------------------------------------------------------------

def _row_style(row_unresolved: bool, no_revenue_yet: bool) -> str:
    if row_unresolved:
        return "background-color: #fce8e6;"  # red-ish — invoice not found
    if no_revenue_yet:
        return "background-color: #fff4ce;"  # yellow — effective month not loaded
    return ""


def _render_view_tab(config: dict[str, Any]) -> None:
    master_path = _master_parquet_path(config)
    rows = load_master_ledger(master_path)

    st.caption(
        f"Master ledger: `{master_path}` — rebuilt automatically each pipeline run "
        f"by appending every promoted `data/raw/YYYY/MM/{MISSHIP_RAW_FILENAME}`."
    )

    if not rows:
        st.info(
            "Master ledger is empty (or has not been built yet). Upload a "
            f"`{MISSHIP_RAW_FILENAME}` and run the pipeline to populate it."
        )
        return

    lookup, available_months = _build_revenue_lookup(config)
    enriched = enrich_with_revenue(rows, lookup)

    total = sum(r.get("amount", 0) for r in enriched)
    unresolved = sum(1 for r in enriched if r.get("_unresolved"))

    c1, c2, c3 = st.columns(3)
    c1.metric("Active rows", len(enriched))
    c2.metric("Total revenue (enriched)", f"${total:,.2f}")
    c3.metric(
        "Unresolved invoices",
        unresolved,
        help="Invoices not found in any month's revenue table.",
    )

    if unresolved:
        st.warning(
            f"{unresolved} invoice(s) could not be resolved against any "
            "available revenue data — see the red rows below. Fix the source "
            "xlsx and re-upload, or wait for the relevant source month to be "
            "loaded."
        )

    display = []
    for r in enriched:
        eff_plain = (r.get("effective_inv_yyyymm") or "").replace("-", "")
        no_rev_yet = bool(eff_plain) and eff_plain not in available_months
        display.append({
            "Invoice #":        r.get("invoice_number", ""),
            "Domain":           r.get("domain", "") or "(any)",
            "Customer":         r.get("customer", ""),
            "Amount":           f"${r.get('amount', 0):,.2f}",
            "Original Month":   r.get("original_inv_yyyymm", ""),
            "Effective Month":  r.get("effective_inv_yyyymm", ""),
            "Source File":      r.get("source_month_yyyymm", ""),
            "Reason":           r.get("reason", ""),
            "Notes":            r.get("notes", ""),
            "_unresolved":      bool(r.get("_unresolved")),
            "_no_revenue_yet":  no_rev_yet,
        })

    try:
        import pandas as pd
        df = pd.DataFrame(display)
        styled = df.style.apply(
            lambda row: [
                _row_style(row["_unresolved"], row["_no_revenue_yet"])
            ] * len(row),
            axis=1,
        ).hide(axis="columns", subset=["_unresolved", "_no_revenue_yet"])
        st.dataframe(styled, use_container_width=True, hide_index=True)
    except Exception:
        # Fallback if pandas styling fails for any reason — still show data.
        cleaned = [
            {k: v for k, v in r.items() if not k.startswith("_")}
            for r in display
        ]
        st.dataframe(cleaned, use_container_width=True, hide_index=True)

    st.caption(
        "🟥 red = invoice not found in any revenue table (likely typo or wrong number). "
        "🟨 yellow = effective month has no curated revenue yet — will apply once "
        "that month is loaded."
    )


def _render_upload_tab(config: dict[str, Any], month: str) -> None:
    st.subheader(f"Upload MisShip xlsx for {month or '(select a month first)'}")

    st.caption(
        f"Expected columns (header row, case-insensitive): "
        f"**INVOICE_NUMBER**, **EFFECTIVE_MONTH** (YYYY-MM), "
        f"DOMAIN (optional), ORIGINAL_MONTH (optional — defaults to upload month), "
        f"REASON (optional), NOTES (optional)."
    )

    with st.expander("xlsx format example"):
        st.code(
            "INVOICE_NUMBER  EFFECTIVE_MONTH  DOMAIN     ORIGINAL_MONTH  REASON           NOTES\n"
            "INV001          2026-06          HSIOUSA    2026-05         shipped late\n"
            "INV002          2026-07                     2026-05         deferred\n",
            language="text",
        )

    if not month or not _MONTH_RE.match(month):
        st.warning("Pick a month in the sidebar first — the upload lands under that month.")
        return

    raw_temp_root = Path(config.get("paths", {}).get("raw_temp_root", _data_root(config) / "raw_temp"))
    existing = raw_temp_root / month[:4] / month[5:7] / MISSHIP_RAW_FILENAME
    if existing.is_file():
        st.info(
            f"A misship.xlsx is already staged at `{existing}` — uploading will "
            f"overwrite it. Promote via **Files / Promote** when ready."
        )

    uploaded = st.file_uploader(
        "MisShip xlsx",
        type=["xlsx"],
        key="misship_xlsx_upload",
        help=f"File will be saved to data/raw_temp/{month[:4]}/{month[5:7]}/{MISSHIP_RAW_FILENAME}.",
    )

    if uploaded is None:
        return

    # Pre-validate before writing — show the user what will land.
    import tempfile
    with tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx") as tmp:
        tmp.write(uploaded.getvalue())
        tmp_path = Path(tmp.name)
    try:
        preview = read_misship_xlsx(tmp_path, upload_yyyymm=month)
    finally:
        try:
            tmp_path.unlink()
        except OSError:
            pass

    st.markdown(f"**Parsed {len(preview.rows)} row(s).**")
    if preview.errors:
        st.error(f"{len(preview.errors)} row(s) had errors and would be skipped on build:")
        for e in preview.errors[:20]:
            st.write(f"- {e}")
        if len(preview.errors) > 20:
            st.write(f"... {len(preview.errors) - 20} more.")

    if preview.rows:
        preview_rows = []
        n_auto = 0
        for r in preview.rows[:50]:
            d = r.to_dict()
            # Empty original_inv_yyyymm is resolved from revenue tables at
            # master-build time — show '(auto)' so the user knows the value
            # they see in View Ledger after running pipeline is the real one.
            if not d.get("original_inv_yyyymm"):
                d["original_inv_yyyymm"] = "(auto — resolved from revenue)"
                n_auto += 1
            preview_rows.append({
                "Invoice #":       d["invoice_number"],
                "Domain":          d["domain"] or "(any)",
                "Original Month":  d["original_inv_yyyymm"],
                "Effective Month": d["effective_inv_yyyymm"],
                "Reason":          d["reason"],
                "Notes":           d["notes"],
            })
        st.dataframe(preview_rows, use_container_width=True, hide_index=True)
        if len(preview.rows) > 50:
            st.caption(f"Showing first 50 of {len(preview.rows)} rows.")
        if n_auto:
            st.caption(
                f"ℹ️ {n_auto} row(s) have no ORIGINAL_MONTH in the xlsx — "
                f"the actual month will be looked up from the revenue tables "
                f"when the master ledger is rebuilt by the pipeline. Rows that "
                f"can't be resolved (invoice not found, or found in multiple "
                f"months) will be reported in **Validation**."
            )

    can_save = bool(preview.rows)
    if not can_save:
        st.error("No valid rows in the file — nothing to save.")
        return

    if st.button("Save to raw_temp", type="primary"):
        try:
            target = save_uploaded_misship(
                uploaded.getvalue(),
                raw_temp_root,
                yyyymm=month,
            )
        except Exception as exc:
            st.error(f"Save failed: {exc}")
            return
        st.success(
            f"Saved to `{target}`. Go to **Files / Promote** to promote this "
            f"month's files, then **Run Pipeline** to rebuild the master ledger."
        )


# -------------------------------------------------------------------------
# Entry point
# -------------------------------------------------------------------------

def render(config: dict[str, Any]) -> None:
    section_header(
        "MisShip Ledger",
        "Track invoices shipped but not yet delivered — defer revenue to a future month.",
    )

    warning_banner(
        "<strong>Data flow:</strong> Upload a <code>misship.xlsx</code> for the "
        "selected reporting month → promote via Files / Promote → run the "
        "pipeline. The master ledger at "
        "<code>data/curated/misship_ledger.parquet</code> is rebuilt every "
        "pipeline run by appending every promoted month's file "
        "(latest-month-wins on duplicate invoice+domain). "
        "<strong>Edits are not supported here</strong> — adjust by re-uploading "
        "a corrected file for the relevant source month."
    )

    month = config.get("month", "")
    if month and "-" not in month and len(month) == 6 and month.isdigit():
        month = f"{month[:4]}-{month[4:]}"

    tab_view, tab_upload = st.tabs(["View Ledger", "Upload"])

    with tab_view:
        _render_view_tab(config)

    with tab_upload:
        _render_upload_tab(config, month)
