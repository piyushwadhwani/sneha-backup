"""
Reporting Automation — Streamlit UI
====================================
Run with:
    python -m streamlit run src/ui/app.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

# ---------------------------------------------------------------------------
# Bootstrap sys.path so all src.* imports resolve from any working directory
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# ---------------------------------------------------------------------------
# Page config (must be the first Streamlit call)
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="Reporting Automation",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ---------------------------------------------------------------------------
# Lazy page imports (after sys.path is set)
# ---------------------------------------------------------------------------
from src.ui.pages import (  # noqa: E402
    advanced,
    analytics,
    anonymization,
    configuration,
    dashboard,
    downloads,
    excel_refresh,
    files,
    logs,
    misship,
    transform,
    validation,
)
from src.ui.services.config_service import (  # noqa: E402
    get_available_months,
    load_pipeline_config,
    patch_config_month,
)

# ---------------------------------------------------------------------------
# Navigation map
# ---------------------------------------------------------------------------
PAGES = {
    "📊 Dashboard": dashboard,
    "⚙️ Configuration": configuration,
    "⬇️ Downloads": downloads,
    "🚢 MisShip Ledger": misship,
    "📁 Files / Promote": files,
    "🔄 Transform / Database": transform,
    "✅ Validation": validation,
    "📄 Excel Reports": excel_refresh,
    "📈 Analytics": analytics,
    "🕵️ Anonymization": anonymization,
    "📋 Logs / Diagnostics": logs,
    "🔧 Advanced": advanced,
}

# ---------------------------------------------------------------------------
# Global CSS tweaks
# ---------------------------------------------------------------------------
st.markdown(
    """
    <style>
      .block-container { padding-top: 1.5rem; padding-bottom: 2rem; }
      section[data-testid="stSidebar"] { min-width: 260px; }
      h3 { margin-top: 0.5rem; }
      [data-testid="stSidebarNav"] { display: none; }
    </style>
    """,
    unsafe_allow_html=True,
)


# ---------------------------------------------------------------------------
# Config loading (cached — press Reload to refresh)
# ---------------------------------------------------------------------------

@st.cache_data(ttl=60, show_spinner="Loading config…")
def _cached_config() -> dict:
    try:
        return load_pipeline_config()
    except Exception as exc:
        return {"_error": str(exc), "month": "", "paths": {}, "company": "—"}


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

def _render_sidebar() -> tuple[dict, str]:
    """Render sidebar controls and return (config, selected_page_key)."""
    with st.sidebar:
        st.markdown("## 📊 Reporting Automation")
        st.divider()

        # Load config
        base_config = _cached_config()

        if "_error" in base_config:
            st.error(f"Config error: {base_config['_error']}")
            st.caption("Check that config/settings.xlsx exists and is valid.")

        # Reload button
        if st.button("🔄 Reload Config", use_container_width=True):
            st.cache_data.clear()
            st.rerun()

        st.divider()

        # Month selector
        st.markdown("**Reporting Month**")
        configured_month = base_config.get("month", "")

        # A custom month added via the expander persists across reruns.
        extra = st.session_state.get("extra_month", "")
        available = get_available_months(base_config)
        if extra and extra not in available:
            available = sorted(set(available) | {extra}, reverse=True)

        if available:
            default = extra or configured_month
            idx = available.index(default) if default in available else 0
            month_select = st.selectbox(
                "Month",
                available,
                index=idx,
                label_visibility="collapsed",
                help="Months are auto-discovered from data/raw/ and data/finalized/. "
                     "Today's month and the next month are always included so you "
                     "can download into a fresh month.",
            )
        else:
            month_select = st.text_input(
                "Month (YYYY-MM)",
                value=configured_month,
                label_visibility="collapsed",
            )

        with st.expander("+ Add a different month", expanded=False):
            new_month = st.text_input(
                "Backfill month (YYYY-MM)",
                value="",
                key="new_month_input",
                help="Use this to pick an arbitrary month not in the list "
                     "(e.g. for a backfill). The raw folder will be created "
                     "on the first download.",
            )
            if st.button("Use this month", use_container_width=True):
                import re as _re
                if _re.fullmatch(r"\d{4}-\d{2}", new_month or ""):
                    st.session_state["extra_month"] = new_month
                    st.rerun()
                else:
                    st.error("Month must be in YYYY-MM format.")

        # Environment selector (informational — pipeline code doesn't use it yet)
        st.markdown("**Environment**")
        env = st.selectbox(
            "Environment",
            ["prod", "dev", "test"],
            index=0,
            label_visibility="collapsed",
        )

        st.divider()

        # Navigation
        st.markdown("**Navigation**")
        page_key = st.radio(
            "Page",
            list(PAGES.keys()),
            label_visibility="collapsed",
        )

        st.divider()

        # Quick-action buttons
        st.markdown("**Quick Actions**")
        from src.ui.services.pipeline_runner import PipelineRunner
        runner = PipelineRunner()

        if st.button("▶ Validate", use_container_width=True):
            if month_select:
                with st.spinner("Validating…"):
                    r = runner.run_validation(month_select)
                if r.success:
                    st.success("Validation passed.")
                else:
                    st.error("Validation failed. See Validation page.")
            else:
                st.warning("Select a month first.")

        if st.button("▶ Run Pipeline", use_container_width=True):
            if month_select:
                if st.session_state.get("pipeline_confirm"):
                    with st.spinner(f"Running pipeline for {month_select}…"):
                        r = runner.run_pipeline(month_select)
                    if r.success:
                        st.success(f"Done in {r.elapsed_seconds}s")
                    else:
                        st.error(f"Failed: {r.error_message}")
                    st.session_state["pipeline_confirm"] = False
                else:
                    st.session_state["pipeline_confirm"] = True
                    st.warning("Click again to confirm pipeline run.")
            else:
                st.warning("Select a month first.")

        st.divider()

        # Footer info
        st.caption(f"Month: **{month_select or '—'}**")
        st.caption(f"Env: **{env}**")
        if base_config.get("company"):
            st.caption(f"Company: {base_config['company']}")

    # Override month in config if user changed it
    if month_select and month_select != configured_month:
        config = patch_config_month(base_config, month_select)
    else:
        config = base_config

    # Store in session_state for cross-page access
    st.session_state["active_config"] = config
    st.session_state["environment"] = env
    st.session_state["reporting_month"] = month_select

    return config, page_key


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    config, page_key = _render_sidebar()
    page_module = PAGES[page_key]
    page_module.render(config)


if __name__ == "__main__":
    main()
else:
    # Streamlit calls the module at import time; run main here too.
    main()
