"""Shared helpers for the 9-page UI.

Provides:
  * ``page_setup`` — common boot for each page (styles + top bar + warehouse).
  * ``list_periods`` — cheap read of control_period for the selectbox.
  * ``selected_period`` / ``selected_period_or_warn`` — read session state.
  * Small path helpers used by Download Raw, Build & Run, etc.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import streamlit as st

# Project root + sys.path bootstrap so `from src...` works regardless of cwd
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src import warehouse  # noqa: E402
from src.ui.components import (  # noqa: E402
    inject_global_styles,
    render_top_bar,
)


# ---------------------------------------------------------------------------
# Warehouse reads
# ---------------------------------------------------------------------------

def list_periods() -> list[dict]:
    """Return all control_period rows as dicts (sorted DESC)."""
    try:
        with warehouse.connect(read_only=True) as conn:
            rows = conn.execute(
                "SELECT report_period, status, finalized_at, finalized_by, "
                "       last_load_run_id, control_total_revenue, "
                "       control_total_gl, updated_at "
                "  FROM control_period ORDER BY report_period DESC"
            ).fetchall()
    except Exception:
        # Schema may not exist yet — initialise and retry.
        try:
            with warehouse.connect() as conn:
                warehouse.init_schema(conn)
                warehouse._ensure_mapping_sha_column(conn)
                rows = conn.execute(
                    "SELECT report_period, status, finalized_at, finalized_by, "
                    "       last_load_run_id, control_total_revenue, "
                    "       control_total_gl, updated_at "
                    "  FROM control_period ORDER BY report_period DESC"
                ).fetchall()
        except Exception:
            return []
    return [
        {
            "period":            r[0],
            "status":            r[1],
            "finalized_at":      r[2],
            "finalized_by":      r[3],
            "last_load_run_id":  r[4],
            "control_total":     float(r[5] or 0.0),
            "control_total_gl":  float(r[6] or 0.0),
            "updated_at":        r[7],
        }
        for r in rows
    ]


def status_map(periods: list[dict]) -> dict[str, str]:
    return {p["period"]: p["status"] for p in periods}


# ---------------------------------------------------------------------------
# Page boot
# ---------------------------------------------------------------------------

def page_setup() -> dict:
    """Run shared chrome and return a dict with `periods`, `status_map`,
    `selected_period` (or None), and `config`.

    Call this once at the top of every page module.
    """
    inject_global_styles()
    cfg = st.session_state.get("active_config", {}) or {}
    periods = list_periods()
    smap = status_map(periods)
    chosen = render_top_bar(
        [p["period"] for p in periods],
        period_status_map=smap,
    )
    return {
        "config":          cfg,
        "periods":         periods,
        "status_map":      smap,
        "selected_period": chosen,
    }


def selected_period() -> str | None:
    return st.session_state.get("selected_period")


def require_period() -> str | None:
    """Display an info banner if no period is selected and return None."""
    p = selected_period()
    if p:
        return p
    st.info("Create a period on **0. Period Management** first, then pick it "
            "from the top bar.")
    return None


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------

def raw_dir_for(period: str, config: dict[str, Any]) -> Path:
    paths = (config or {}).get("paths", {}) or {}
    raw_root = Path(paths.get("raw_root", "data/raw"))
    if not raw_root.is_absolute():
        raw_root = PROJECT_ROOT / raw_root
    year, month = period.split("-")
    return raw_root / year / month


def mappings_dir(config: dict[str, Any]) -> Path:
    paths = (config or {}).get("paths", {}) or {}
    p = Path(paths.get("mappings_current_dir", "mappings/current"))
    if not p.is_absolute():
        p = PROJECT_ROOT / p
    return p


def exports_dir() -> Path:
    return PROJECT_ROOT / "data" / "exports"
