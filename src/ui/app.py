"""
Finance Automation Reporting System — Streamlit UI (Phase 6 redesign)
=====================================================================

Nine-page UI with a sticky left rail and shared top bar. Native
``st.navigation`` + ``st.Page`` routing (Streamlit >= 1.36 supported; falls
back to a sidebar radio if unavailable).

The CSS-leak bug from Phase 5 is fixed by emitting one global stylesheet
via ``st.html`` and rendering all chrome through class-based components.

Run:
    python -m streamlit run src/ui/app.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

# ---------------------------------------------------------------------------
# Bootstrap sys.path so src.* imports resolve from any working directory
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# ---------------------------------------------------------------------------
# Page config (must be the first Streamlit call)
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="Finance Automation Reporting System",
    page_icon="$",
    layout="wide",
    initial_sidebar_state="expanded",
)

from src.ui.components import inject_global_styles  # noqa: E402


inject_global_styles()


# ---------------------------------------------------------------------------
# Sidebar header + footer (rendered once per run, always-visible)
# ---------------------------------------------------------------------------

def _render_sidebar_chrome() -> None:
    with st.sidebar:
        st.html(
            '<div class="sidebar-header">'
            '<span class="sidebar-header__glyph">&#9670;</span>'
            '<div>'
            '<div class="sidebar-header__text">Finance Automation</div>'
            '<div class="sidebar-header__sub">Reporting System</div>'
            '</div>'
            '</div>'
        )


def _render_sidebar_footer() -> None:
    with st.sidebar:
        with st.expander("Settings", expanded=False):
            st.caption("Pipeline configuration is sourced from "
                       "`config/settings.xlsx`. Reload after editing.")
            if st.button("Reload config cache", use_container_width=True,
                         key="settings_reload_cfg"):
                st.cache_data.clear()
                st.toast("Config cache cleared.", icon="↻")
                st.rerun()
            cfg = st.session_state.get("active_config", {})
            if isinstance(cfg, dict):
                st.caption(f"Company: **{cfg.get('company', '—')}**")
            st.caption(f"Warehouse: `data/warehouse.duckdb`")

        st.html(
            '<div class="sidebar-user">'
            '<span class="sidebar-user__avatar">AD</span>'
            '<div class="sidebar-user__meta">'
            '<div class="sidebar-user__name">Admin User</div>'
            '<div class="sidebar-user__role">admin@local</div>'
            '</div>'
            '</div>'
        )


# ---------------------------------------------------------------------------
# Page registry — order drives the left rail
# ---------------------------------------------------------------------------

def _page_specs() -> list[tuple[str, str, str]]:
    """Return (title, module_path, icon) tuples."""
    return [
        ("0. Period Management",   "src/ui/pages/period_management.py",   "$"),
        ("1. Download Raw Data",   "src/ui/pages/download_raw.py",        "$"),
        ("2. Mapping Updates",     "src/ui/pages/mapping_updates.py",     "$"),
        ("3. MissShip Ledger",     "src/ui/pages/missship_ledger.py",     "$"),
        ("4. Build & Run",         "src/ui/pages/build_run.py",           "$"),
        ("5. Validation",          "src/ui/pages/validation.py",          "$"),
        ("6. Download Reports",    "src/ui/pages/download_reports.py",    "$"),
        ("7. Analytics",           "src/ui/pages/analytics.py",           "$"),
        ("8. Logs / Diagnostics",  "src/ui/pages/logs_diagnostics.py",    "$"),
    ]


# ---------------------------------------------------------------------------
# Cached config bootstrap
# ---------------------------------------------------------------------------

@st.cache_data(ttl=120, show_spinner=False)
def _cached_config() -> dict:
    try:
        from src.ui.services.config_service import load_pipeline_config
        return load_pipeline_config()
    except Exception as exc:
        return {"_error": str(exc), "paths": {}, "company": "—"}


def main() -> None:
    cfg = _cached_config()
    st.session_state["active_config"] = cfg

    _render_sidebar_chrome()

    pages_def = _page_specs()
    project_root = PROJECT_ROOT

    use_native = hasattr(st, "navigation") and hasattr(st, "Page")

    if use_native:
        page_objs = [
            st.Page(
                str(project_root / rel_path),
                title=title,
                url_path=Path(rel_path).stem,
                default=(idx == 0),
            )
            for idx, (title, rel_path, _icon) in enumerate(pages_def)
        ]
        nav = st.navigation(page_objs, position="sidebar")
        _render_sidebar_footer()
        nav.run()
    else:
        # Fallback for older Streamlit (<1.36): sidebar radio + dynamic import.
        with st.sidebar:
            labels = [t for (t, _r, _i) in pages_def]
            chosen = st.radio("Navigate", labels, label_visibility="collapsed",
                              key="_fallback_nav")
        _render_sidebar_footer()
        idx = labels.index(chosen)
        title, rel_path, _icon = pages_def[idx]
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            f"_far_page_{idx}", str(project_root / rel_path)
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)  # type: ignore


main()
