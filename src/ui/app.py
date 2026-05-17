"""
Reporting Automation — Streamlit UI
====================================

Phase 4 of the database-transformation initiative collapsed the per-month
foldered lifecycle into a single warehouse DB at data/warehouse.duckdb.
The UI mirrors that:

    Period Operations  — upload + load + finalize/unfinalize (one Run button)
    Dashboard          — warehouse-wide KPI overview
    Export             — generate xlsx from the warehouse
    Configuration      — view + validate config/settings.xlsx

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
    configuration,
    dashboard,
    excel_refresh,
    period_operations,
)

# ---------------------------------------------------------------------------
# Navigation
# ---------------------------------------------------------------------------
# Period Operations is the default landing page (first entry).
PAGES = {
    "Period Operations": period_operations,
    "Dashboard":         dashboard,
    "Export":            excel_refresh,
    "Configuration":     configuration,
}

# ---------------------------------------------------------------------------
# Global CSS tweaks
# ---------------------------------------------------------------------------
st.markdown(
    """
    <style>
      .block-container { padding-top: 1.5rem; padding-bottom: 2rem; }
      section[data-testid="stSidebar"] { min-width: 240px; }
      h3 { margin-top: 0.5rem; }
      [data-testid="stSidebarNav"] { display: none; }
    </style>
    """,
    unsafe_allow_html=True,
)


# ---------------------------------------------------------------------------
# Config (cached; the Period Operations page doesn't need a month picker —
# every operation is scoped to a period the user picks in-page).
# ---------------------------------------------------------------------------

@st.cache_data(ttl=60, show_spinner="Loading config…")
def _cached_config() -> dict:
    try:
        from src.ui.services.config_service import load_pipeline_config
        return load_pipeline_config()
    except Exception as exc:
        return {"_error": str(exc), "paths": {}, "company": "—"}


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

def _render_sidebar() -> tuple[dict, str]:
    with st.sidebar:
        st.markdown("## Reporting Automation")
        st.divider()

        cfg = _cached_config()
        if "_error" in cfg:
            st.error(f"Config error: {cfg['_error']}")

        if st.button("Reload Config", use_container_width=True):
            st.cache_data.clear()
            st.rerun()

        st.divider()

        st.markdown("**Navigation**")
        page_key = st.radio(
            "Page",
            list(PAGES.keys()),
            label_visibility="collapsed",
        )

        st.divider()
        if cfg.get("company"):
            st.caption(f"Company: {cfg['company']}")
        st.caption("Warehouse: `data/warehouse.duckdb`")

    st.session_state["active_config"] = cfg
    return cfg, page_key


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
