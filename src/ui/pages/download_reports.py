"""Page 6 — Download Reports."""
from __future__ import annotations

import io
import zipfile
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from src import warehouse
from src.ui.components import (
    format_period_short,
    section_title,
)
from src.ui.services.page_helpers import (
    exports_dir,
    page_setup,
    require_period,
)


_REPORTS = [
    "Customer Contribution Summary",
    "Revenue Summary",
    "Backlog Summary",
    "GL Summary",
    "MissShip Analysis",
]


def _query_for(report: str, period: str) -> pd.DataFrame:
    with warehouse.connect(read_only=True) as conn:
        if report == "Revenue Summary":
            return conn.execute(
                "SELECT inv_yyyymm, end_cust, oem_re, channel, "
                "       SUM(ext_inv_val) AS revenue_usd, "
                "       SUM(ext_gm)      AS margin_usd, "
                "       COUNT(*)         AS rows "
                "  FROM fact_revenue_adjusted WHERE report_period = ? "
                " GROUP BY 1,2,3,4 ORDER BY revenue_usd DESC",
                [period],
            ).fetchdf()
        if report == "Customer Contribution Summary":
            return conn.execute(
                "SELECT end_cust, bill_to, oem_re, "
                "       SUM(ext_inv_val) AS revenue_usd, "
                "       SUM(ext_gm)      AS margin_usd "
                "  FROM fact_revenue_adjusted WHERE report_period = ? "
                " GROUP BY 1,2,3 ORDER BY revenue_usd DESC",
                [period],
            ).fetchdf()
        if report == "Backlog Summary":
            return conn.execute(
                "SELECT due_yyyymm, end_cust, item_group, "
                "       SUM(backlog_qty) AS backlog_qty, "
                "       SUM(ext_backlog_val_usd) AS backlog_usd "
                "  FROM fact_backlog WHERE report_period = ? "
                " GROUP BY 1,2,3 ORDER BY backlog_usd DESC NULLS LAST",
                [period],
            ).fetchdf()
        if report == "GL Summary":
            return conn.execute(
                "SELECT account_code, description, "
                "       SUM(debit)  AS debit, "
                "       SUM(credit) AS credit, "
                "       SUM(debit) - SUM(credit) AS net "
                "  FROM fact_gl WHERE report_period = ? "
                " GROUP BY 1,2 ORDER BY ABS(net) DESC",
                [period],
            ).fetchdf()
        if report == "MissShip Analysis":
            return conn.execute(
                "SELECT origin_period, deferred_to_period, reason, "
                "       COUNT(*) AS rows, "
                "       COUNT(DISTINCT invoice_number) AS invoices "
                "  FROM fact_misship_ledger "
                " WHERE origin_period = ? OR deferred_to_period = ? "
                " GROUP BY 1,2,3 ORDER BY 1, 2",
                [period, period],
            ).fetchdf()
        return pd.DataFrame()


def _write_xlsx(df: pd.DataFrame, sheet: str) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        df.to_excel(w, sheet_name=sheet, index=False)
    return buf.getvalue()


def _write_csv(df: pd.DataFrame) -> bytes:
    return df.to_csv(index=False).encode("utf-8")


def _save_to_exports(content: bytes, period: str, suffix: str) -> Path:
    out = exports_dir() / period.split("-")[0] / period.split("-")[1]
    out.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    target = out / f"{period}_{suffix}_{ts}"
    target.write_bytes(content)
    return target


def _recent_runs() -> list[dict]:
    root = exports_dir()
    if not root.exists():
        return []
    out: list[dict] = []
    for p in sorted(root.rglob("*"), key=lambda x: x.stat().st_mtime if x.exists() else 0,
                    reverse=True):
        if p.is_file():
            stat = p.stat()
            out.append({
                "File":     p.name,
                "Period":   p.parent.parent.name + "-" + p.parent.name,
                "Size":     f"{stat.st_size / 1024:,.1f} KB",
                "Created":  datetime.fromtimestamp(stat.st_mtime)
                            .strftime("%Y-%m-%d %H:%M"),
            })
        if len(out) >= 50:
            break
    return out


def render() -> None:
    page_setup()
    period = require_period()
    if not period:
        return

    section_title("6. Download Reports", lead=format_period_short(period))

    left, right = st.columns([2, 3])
    with left:
        section_title("Available Reports")
        report = st.radio("Pick a report", _REPORTS, key="dl_report",
                          label_visibility="collapsed")

    with right:
        section_title("Report Parameters")
        st.text_input("Period", value=period, disabled=True,
                      key=f"dl_period_display_{period}")
        fmt = st.selectbox("Format", ["Excel (XLSX)", "CSV"], key="dl_format")
        st.checkbox("Include Details", value=False, key="dl_inc_details")
        st.checkbox("Include Previous Period Comparison",
                    value=False, key="dl_inc_prev")
        st.checkbox("Include Variance Analysis", value=False, key="dl_inc_var")

        run = st.button("Run Report", type="primary",
                        use_container_width=True, key="dl_run_btn")
        if run:
            try:
                df = _query_for(report, period)
            except Exception as exc:
                st.error(f"Query failed: {exc}")
                df = None
            if df is not None:
                if df.empty:
                    st.warning("Report returned no rows.")
                else:
                    sheet = report.replace(" ", "_")[:31] or "report"
                    if fmt == "CSV":
                        content = _write_csv(df)
                        ext, mime = "csv", "text/csv"
                    else:
                        content = _write_xlsx(df, sheet)
                        ext = "xlsx"
                        mime = ("application/vnd.openxmlformats-"
                                "officedocument.spreadsheetml.sheet")
                    saved = _save_to_exports(content, period,
                                             f"{sheet}.{ext}".replace(".", "_") + f".{ext}")
                    st.success(f"Wrote {len(df):,} rows. Saved to "
                               f"`{saved.relative_to(exports_dir().parent.parent)}`")
                    st.download_button(
                        "Download file",
                        data=content,
                        file_name=saved.name,
                        mime=mime,
                        use_container_width=True,
                        key="dl_dl_btn",
                    )

    section_title("Recent Runs")
    rr = _recent_runs()
    if rr:
        st.dataframe(rr, use_container_width=True, hide_index=True)
    else:
        st.caption("No exports written yet.")

    # ---- Download all reports for this period as a single zip ----
    if st.button("Download All Reports (ZIP)", use_container_width=True,
                 key="dl_all_btn"):
        try:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                for r in _REPORTS:
                    try:
                        df = _query_for(r, period)
                        if df.empty:
                            continue
                        sheet = r.replace(" ", "_")[:31]
                        zf.writestr(f"{period}_{sheet}.xlsx",
                                    _write_xlsx(df, sheet))
                    except Exception as exc:
                        zf.writestr(f"_ERROR_{r}.txt", f"{exc}")
            st.download_button(
                "Save ZIP",
                data=buf.getvalue(),
                file_name=f"{period}_reports.zip",
                mime="application/zip",
                use_container_width=True,
                key="dl_zip_save",
            )
        except Exception as exc:
            st.error(f"ZIP failed: {exc}")


render()
