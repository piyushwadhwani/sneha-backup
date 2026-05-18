"""Page 1 — Download Raw Data.

Per-file status table for the selected period + upload zone. A button labelled
"Download from QAD" is rendered disabled with an explanatory tooltip — direct
QAD integration is out of scope.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import streamlit as st

from src.ui.components import (
    page_title,
    section_title,
    status_pill,
)
from src.ui.services.page_helpers import (
    page_setup,
    raw_dir_for,
    require_period,
)

# Each row describes a logical file type and the substrings used to detect it
# in data/raw/YYYY/MM/. We don't enforce a single filename because the raw
# folder contains per-site files (e.g. HSIOUSA_REVENUE.xlsx).
_FILE_TYPES: list[tuple[str, str, str, tuple[str, ...]]] = [
    # (label,        source,           default_fname,        match-substrings)
    ("Revenue",      "QAD (manual)",   "revenue.xlsx",       ("revenue",)),
    ("Item Cost",    "QAD (manual)",   "item_cost.xlsx",     ("itemcost", "item_cost")),
    ("Backlog",      "QAD (manual)",   "order_backlog.xlsx", ("backlog",)),
    ("GL / TB",      "QAD (manual)",   "gl_transactions.xlsx",
                                                            ("trial_balance", "gl", "tb")),
    ("MissShip",     "Manual upload",  "misship.xlsx",       ("misship",)),
]


def _scan_raw_dir(raw_dir: Path) -> list[dict]:
    """Return rows describing presence/status of each file type."""
    files_on_disk: list[Path] = []
    if raw_dir.exists():
        files_on_disk = [f for f in raw_dir.iterdir() if f.is_file()
                         and f.suffix.lower() in (".xlsx", ".xls", ".csv")]

    rows: list[dict] = []
    for label, source, default_name, needles in _FILE_TYPES:
        matches = [
            f for f in files_on_disk
            if any(n in f.name.lower() for n in needles)
        ]
        if matches:
            # Pick the largest (most recently modified) match as canonical
            matches.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            picked = matches[0]
            stat = picked.stat()
            rows.append({
                "File Type":      label,
                "Source":         source,
                "File Name":      ", ".join(p.name for p in matches[:3])
                                  + (f" (+{len(matches)-3})" if len(matches) > 3 else ""),
                "Downloaded At":  datetime.fromtimestamp(stat.st_mtime)
                                  .strftime("%Y-%m-%d %H:%M"),
                "Status":         "OK",
                "_default_name":  default_name,
            })
        else:
            rows.append({
                "File Type":      label,
                "Source":         source,
                "File Name":      f"(expected: {default_name})",
                "Downloaded At":  "",
                "Status":         "MISSING",
                "_default_name":  default_name,
            })
    return rows


def _render_status_table(rows: list[dict], period: str) -> None:
    display = [
        {
            "File Type":     r["File Type"],
            "Source":        r["Source"],
            "Period":        period,
            "File Name":     r["File Name"],
            "Downloaded At": r["Downloaded At"],
            "Status":        r["Status"],
        }
        for r in rows
    ]
    st.dataframe(
        display,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Status": st.column_config.TextColumn(width="small"),
        },
    )


def _render_history(raw_dir: Path) -> None:
    if not raw_dir.exists():
        st.caption("No files in the raw folder yet.")
        return
    files = sorted(
        [f for f in raw_dir.iterdir() if f.is_file()],
        key=lambda p: p.stat().st_mtime, reverse=True,
    )
    if not files:
        st.caption("No files in the raw folder yet.")
        return
    rows = [
        {
            "File":     f.name,
            "Size":     f"{f.stat().st_size / 1024:,.1f} KB",
            "Modified": datetime.fromtimestamp(f.stat().st_mtime)
                        .strftime("%Y-%m-%d %H:%M:%S"),
        }
        for f in files
    ]
    st.dataframe(rows, use_container_width=True, hide_index=True)


def render() -> None:
    ctx = page_setup()
    period = require_period()
    if not period:
        return

    raw_dir = raw_dir_for(period, ctx["config"])
    raw_dir.mkdir(parents=True, exist_ok=True)

    left_col, action_col = section_title("1. Download Raw Data", action=True)
    with action_col:
        if st.button("Refresh", use_container_width=True, key="dr_refresh"):
            st.rerun()

    rows = _scan_raw_dir(raw_dir)
    section_title("Download Center")
    _render_status_table(rows, period)

    # Summary pill row
    missing = [r["File Type"] for r in rows if r["Status"] == "MISSING"]
    if missing:
        st.html(
            '<div class="muted-caption">Missing: '
            + ", ".join(missing)
            + "</div>"
        )
    else:
        status_pill("ALL FILES PRESENT", kind="ok")

    section_title("Upload")
    upload_col, qad_col = st.columns([3, 2])
    with upload_col:
        uploaded = st.file_uploader(
            "Drop one or more .xlsx files for this period",
            type=["xlsx", "csv"],
            accept_multiple_files=True,
            key=f"dr_upload_{period}",
        )
        if uploaded:
            for u in uploaded:
                target = raw_dir / u.name
                try:
                    target.write_bytes(u.getbuffer())
                    st.toast(f"Saved {u.name}", icon="✓")
                except OSError as exc:
                    st.error(f"Save failed for {u.name}: {exc}")
            st.rerun()
    with qad_col:
        st.button(
            "Download from QAD",
            disabled=True,
            use_container_width=True,
            help="Manual upload only — QAD integration not yet wired.",
            key="dr_qad_btn",
        )
        st.caption("Manual upload only — QAD integration not yet wired.")

    section_title("Download History")
    _render_history(raw_dir)


render()
