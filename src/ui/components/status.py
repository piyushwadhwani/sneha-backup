"""Reusable Streamlit status display components."""
from __future__ import annotations

import streamlit as st


# ---------------------------------------------------------------------------
# Badge helpers
# ---------------------------------------------------------------------------

_BADGE_CSS = {
    "pass":    "background:#1a7f37;color:#fff;padding:2px 10px;border-radius:12px;font-size:0.8em;font-weight:600",
    "warn":    "background:#9a6700;color:#fff;padding:2px 10px;border-radius:12px;font-size:0.8em;font-weight:600",
    "fail":    "background:#cf222e;color:#fff;padding:2px 10px;border-radius:12px;font-size:0.8em;font-weight:600",
    "info":    "background:#0969da;color:#fff;padding:2px 10px;border-radius:12px;font-size:0.8em;font-weight:600",
    "neutral": "background:#6e7781;color:#fff;padding:2px 10px;border-radius:12px;font-size:0.8em;font-weight:600",
}


def badge(label: str, kind: str = "neutral") -> str:
    """Return an inline HTML badge string."""
    style = _BADGE_CSS.get(kind, _BADGE_CSS["neutral"])
    return f'<span style="{style}">{label}</span>'


def status_badge(success: bool | None, label_ok: str = "OK", label_fail: str = "FAIL") -> str:
    if success is True:
        return badge(label_ok, "pass")
    if success is False:
        return badge(label_fail, "fail")
    return badge("—", "neutral")


# ---------------------------------------------------------------------------
# Pipeline result display
# ---------------------------------------------------------------------------

def show_pipeline_result(result) -> None:
    """Render a PipelineResult inside the current Streamlit context."""
    if result.success:
        st.success(f"**{result.step_name}** completed in {result.elapsed_seconds}s")
    else:
        st.error(f"**{result.step_name}** failed after {result.elapsed_seconds}s"
                 + (f": {result.error_message}" if result.error_message else ""))

    if result.combined_output:
        with st.expander("Output / Logs", expanded=not result.success):
            st.code(result.combined_output, language=None)


# ---------------------------------------------------------------------------
# Pipeline step status cards (used on Dashboard)
# ---------------------------------------------------------------------------

_STEP_ICONS = {
    "done": "✅",
    "warn": "⚠️",
    "fail": "❌",
    "pending": "⏳",
    "skip": "—",
}


def step_card(col, label: str, status: str, detail: str = "") -> None:
    """Render a small status card inside a Streamlit column."""
    icon = _STEP_ICONS.get(status, "—")
    col.markdown(
        f"""
        <div style="border:1px solid #d0d7de;border-radius:8px;padding:12px 14px;
                    background:#f6f8fa;min-height:80px">
          <div style="font-size:1.4em">{icon}</div>
          <div style="font-weight:600;margin-top:4px">{label}</div>
          <div style="font-size:0.8em;color:#57606a;margin-top:2px">{detail or '—'}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# Inline banners
# ---------------------------------------------------------------------------

def info_banner(message: str) -> None:
    st.markdown(
        f'<div style="background:#ddf4ff;border:1px solid #54aeff;border-radius:6px;'
        f'padding:10px 14px;margin-bottom:8px">{message}</div>',
        unsafe_allow_html=True,
    )


def warning_banner(message: str) -> None:
    st.markdown(
        f'<div style="background:#fff8c5;border:1px solid #d4a72c;border-radius:6px;'
        f'padding:10px 14px;margin-bottom:8px">{message}</div>',
        unsafe_allow_html=True,
    )


def danger_banner(message: str) -> None:
    st.markdown(
        f'<div style="background:#ffebe9;border:1px solid #ff8182;border-radius:6px;'
        f'padding:10px 14px;margin-bottom:8px">{message}</div>',
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# Section header
# ---------------------------------------------------------------------------

def section_header(title: str, subtitle: str = "") -> None:
    st.markdown(f"### {title}")
    if subtitle:
        st.caption(subtitle)
    st.divider()
