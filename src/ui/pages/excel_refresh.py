"""Export — emit a multi-sheet xlsx for a period straight from the warehouse.

One period selectbox + one Export button. Generates an xlsx with:
  - fact_revenue_adjusted (Sheet name: revenue_adjusted)
  - fact_backlog          (Sheet name: backlog)
  - fact_gl               (Sheet name: gl)

Output goes to data/exports/YYYY/MM/<period>_export_<ts>.xlsx and is offered
as a download via st.download_button.
"""
from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path
from typing import Any

import streamlit as st

from src import warehouse


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent.parent


def _exports_dir_for(period: str) -> Path:
    year, month = period.split("-")
    return _project_root() / "data" / "exports" / year / month


def render(config: dict[str, Any] | None = None) -> None:
    st.markdown("### Export")
    st.caption(
        "Generate a multi-sheet xlsx from the warehouse "
        "(fact_revenue_adjusted + fact_backlog + fact_gl)."
    )
    st.divider()

    # List of known periods
    try:
        with warehouse.connect(read_only=True) as conn:
            periods = [
                r[0]
                for r in conn.execute(
                    "SELECT report_period FROM control_period ORDER BY report_period DESC"
                ).fetchall()
            ]
    except Exception as exc:
        st.error(f"Could not open warehouse: {exc}")
        return

    if not periods:
        st.info(
            "No periods available. Load at least one period via "
            "**Period Operations** first."
        )
        return

    period = st.selectbox("Period", periods, key="export_period")

    if not st.button("Export to xlsx", type="primary"):
        return

    try:
        import pandas as pd

        with warehouse.connect(read_only=True) as conn:
            df_rev = conn.execute(
                "SELECT * FROM fact_revenue_adjusted WHERE report_period = ?",
                [period],
            ).fetchdf()
            df_bk = conn.execute(
                "SELECT * FROM fact_backlog WHERE report_period = ?",
                [period],
            ).fetchdf()
            df_gl = conn.execute(
                "SELECT * FROM fact_gl WHERE report_period = ?",
                [period],
            ).fetchdf()
    except Exception as exc:
        st.error(f"Export failed: {exc}")
        return

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = _exports_dir_for(period)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{period}_export_{ts}.xlsx"

    try:
        with pd.ExcelWriter(target, engine="openpyxl") as writer:
            df_rev.to_excel(writer, sheet_name="revenue_adjusted", index=False)
            df_bk.to_excel(writer, sheet_name="backlog", index=False)
            df_gl.to_excel(writer, sheet_name="gl", index=False)
    except Exception as exc:
        st.error(f"Could not write xlsx: {exc}")
        return

    st.success(
        f"Wrote {len(df_rev):,} revenue rows, {len(df_bk):,} backlog rows, "
        f"{len(df_gl):,} gl rows to `{target}`."
    )

    # Also offer an in-browser download
    try:
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as writer:
            df_rev.to_excel(writer, sheet_name="revenue_adjusted", index=False)
            df_bk.to_excel(writer, sheet_name="backlog", index=False)
            df_gl.to_excel(writer, sheet_name="gl", index=False)
        st.download_button(
            "Download the xlsx",
            data=buf.getvalue(),
            file_name=target.name,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    except Exception:
        # In-memory write is a nice-to-have — the file is already on disk.
        pass
