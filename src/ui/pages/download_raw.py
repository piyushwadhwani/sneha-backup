"""Page 1 — Download Raw Data.

Per-file status table for the selected period + upload zone. Phase 7 wires
the "Download from QAD" button to a real Playwright-driven download that
runs inside this Streamlit process. Credentials are collected via a modal
dialog; the password may be sourced from the ``QAD_PASSWORD`` environment
variable.
"""
from __future__ import annotations

import os
import traceback
from datetime import datetime
from pathlib import Path

import streamlit as st

from src.ui.components import (
    page_title,
    section_title,
    status_pill,
)
from src.ui.components.qad_credentials import render_qad_credentials_form
from src.ui.components.qad_progress import with_qad_progress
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
    ("Revenue",      "QAD",            "revenue.xlsx",       ("revenue",)),
    ("Item Cost",    "QAD",            "item_cost.xlsx",     ("itemcost", "item_cost")),
    ("Backlog",      "QAD",            "order_backlog.xlsx", ("backlog",)),
    ("GL / TB",      "QAD",            "gl_transactions.xlsx",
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
            "":              "DL" if r["Source"] == "QAD" else "",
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
            "": st.column_config.TextColumn(
                "DL",
                width="small",
                help="QAD-sourced rows can be re-downloaded via the per-row "
                     "control below the table.",
            ),
            "Status": st.column_config.TextColumn(width="small"),
        },
    )


def _qad_source_keys(config: dict) -> list[str]:
    """Return enabled qad_report source keys from the active config."""
    sources = (config or {}).get("download_sources", {}) or {}
    return [
        key for key, src in sources.items()
        if bool(src.get("enabled"))
        and str(src.get("source_type", "")).lower() == "qad_report"
    ]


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


# ---------------------------------------------------------------------------
# QAD download flow
# ---------------------------------------------------------------------------

def _run_qad_download(
    period: str,
    config: dict,
    credentials: dict,
    sources: list[str] | None,
) -> None:
    """Execute the QAD download under an st.status spinner."""
    from src.download import download_period  # local import — heavy module

    label = (
        "Downloading from QAD ..."
        if not sources
        else f"Downloading {len(sources)} source(s) from QAD ..."
    )
    with st.status(label, expanded=True) as status:
        progress_cb = with_qad_progress(status)
        try:
            results = download_period(
                period,
                config,
                credentials,
                sources=sources,
                progress_callback=progress_cb,
            )
        except Exception as exc:
            status.update(label="QAD download failed", state="error")
            st.error(f"QAD download failed: {exc}")
            with st.expander("Traceback"):
                st.code(traceback.format_exc(), language="text")
            return

        ok = sum(1 for r in results.values() if r.status == "downloaded")
        failed = sum(1 for r in results.values() if r.status == "failed")
        if failed == 0 and ok > 0:
            status.update(label=f"Downloaded {ok} file(s)", state="complete")
            st.toast(f"{ok} file(s) downloaded.", icon="✅")
        elif ok == 0 and failed == 0:
            status.update(label="No files downloaded (nothing to do)", state="complete")
            st.info("No enabled QAD sources matched the request.")
        elif failed > 0 and ok > 0:
            status.update(
                label=f"Partial: {ok} ok, {failed} failed", state="error",
            )
            st.warning(
                f"{ok} downloaded, {failed} failed. See the per-source lines "
                "above."
            )
        else:
            status.update(label=f"All {failed} download(s) failed", state="error")
            st.error(
                f"{failed} downloads failed. See the per-source lines above."
            )

        # Show failure details inline.
        failures = {k: r for k, r in results.items() if r.status == "failed"}
        if failures:
            with st.expander(f"{len(failures)} failed download(s) — details"):
                for key, r in failures.items():
                    st.markdown(f"**{key}** — `{r.error or '(no error message)'}`")


# Streamlit ≥1.33 supports @st.dialog as a modal.  We wrap the credentials
# form in one so the user sees a focused popup, not inline form chrome.
@st.dialog("Download from QAD")
def _qad_credentials_dialog(period: str, config: dict, sources: list[str] | None) -> None:
    if sources:
        if len(sources) == 1:
            st.caption(f"Re-downloading **{sources[0]}** for {period}.")
        else:
            st.caption(
                f"Downloading {len(sources)} source(s) for {period}: "
                + ", ".join(sources)
            )
    else:
        st.caption(f"Downloading **all enabled QAD sources** for {period}.")

    creds = render_qad_credentials_form(
        form_key=f"qad_creds_{period}_{'_'.join(sources or ['all'])}",
        title="QAD credentials",
        submit_label="Start Download",
    )
    if creds is None:
        return

    # We close the dialog by stashing the request on session_state and
    # rerunning — the main render() will pick it up and execute outside the
    # dialog so st.status renders in the page, not inside the modal.
    st.session_state["__pending_qad_download__"] = {
        "period":  period,
        "sources": sources,
        "creds":   creds,
    }
    st.rerun()


def render() -> None:
    ctx = page_setup()
    period = require_period()
    if not period:
        return

    config = ctx["config"]
    raw_dir = raw_dir_for(period, config)
    raw_dir.mkdir(parents=True, exist_ok=True)

    left_col, action_col = section_title("1. Download Raw Data", action=True)
    with action_col:
        if st.button("Refresh", use_container_width=True, key="dr_refresh"):
            st.rerun()

    # If the dialog deposited a request before this rerun, drain it.
    # Two-phase: the first render after dismissal just clears the modal
    # (st.rerun closes it but the *next* render is when the page actually
    # paints without the modal). Only on the second render do we kick off
    # the long, blocking Playwright session — otherwise the modal stays
    # visually overlaid on the page until download completes.
    pending = st.session_state.get("__pending_qad_download__")
    if pending and pending.get("period") == period:
        if not st.session_state.get("__qad_download_armed__"):
            st.session_state["__qad_download_armed__"] = True
            st.rerun()
        st.session_state.pop("__qad_download_armed__", None)
        st.session_state.pop("__pending_qad_download__", None)
        _run_qad_download(
            pending["period"],
            config,
            pending["creds"],
            pending.get("sources"),
        )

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
                    st.toast(f"Saved {u.name}", icon="✅")
                except OSError as exc:
                    st.error(f"Save failed for {u.name}: {exc}")
            st.rerun()
    with qad_col:
        qad_keys = _qad_source_keys(config)
        env_pwd_set = bool(os.environ.get("QAD_PASSWORD", "").strip())

        if not qad_keys:
            st.button(
                "Download from QAD",
                disabled=True,
                use_container_width=True,
                help="No QAD sources are enabled in config/settings.xlsx.",
                key="dr_qad_btn",
            )
            st.caption("No QAD sources enabled in settings.")
        else:
            env_totp_set = bool(os.environ.get("QAD_AUTHENTICATOR_TOKEN", "").strip())
            if st.button(
                "Download from QAD",
                use_container_width=True,
                key="dr_qad_btn",
                type="primary",
            ):
                # Fast-path: if BOTH env vars are set, skip the modal entirely
                # so unattended/dev loops don't keep popping a dialog.  We
                # still pass the credentials dict to ensure Tkinter is never
                # invoked from a Streamlit context.
                if env_pwd_set and env_totp_set:
                    st.session_state["__pending_qad_download__"] = {
                        "period":  period,
                        "sources": None,
                        "creds":   {
                            "password": os.environ["QAD_PASSWORD"].strip(),
                            "totp":     os.environ["QAD_AUTHENTICATOR_TOKEN"].strip(),
                        },
                    }
                    st.rerun()
                else:
                    _qad_credentials_dialog(period, config, None)

            if env_pwd_set and env_totp_set:
                st.caption("QAD_PASSWORD and QAD_AUTHENTICATOR_TOKEN env vars "
                           "detected — credentials dialog will be skipped.")
            elif env_pwd_set:
                st.caption("QAD_PASSWORD env var detected — leave the "
                           "password field blank to use it.")
            else:
                st.caption("Will prompt for password + TOTP. Set "
                           "QAD_PASSWORD env var to skip the password.")

    # Per-row re-download UX.
    qad_keys = _qad_source_keys(config)
    if qad_keys:
        section_title("Re-download a single source")
        rd_col1, rd_col2 = st.columns([4, 2])
        with rd_col1:
            chosen = st.selectbox(
                "Source",
                qad_keys,
                key=f"dr_rd_pick_{period}",
                help="Pick one source to re-download — the credentials "
                     "form will open in a modal.",
            )
        with rd_col2:
            st.write("")  # vertical alignment
            if st.button(
                "Re-download",
                use_container_width=True,
                key=f"dr_rd_go_{period}",
                disabled=not chosen,
            ):
                env_pwd = os.environ.get("QAD_PASSWORD", "").strip()
                env_totp = os.environ.get("QAD_AUTHENTICATOR_TOKEN", "").strip()
                if env_pwd and env_totp:
                    st.session_state["__pending_qad_download__"] = {
                        "period":  period,
                        "sources": [chosen],
                        "creds":   {"password": env_pwd, "totp": env_totp},
                    }
                    st.rerun()
                else:
                    _qad_credentials_dialog(period, config, [chosen])

    section_title("Download History")
    _render_history(raw_dir)


render()
