"""
Reporting Automation — NiceGUI UI
===================================
Run with:
    python -m app.ui_nicegui.main

Or via the shortcut:
    python app/ui_nicegui/main.py
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Bootstrap sys.path so all src.* imports resolve from any working directory
# ---------------------------------------------------------------------------
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from fastapi import Request  # noqa: E402
from nicegui import ui  # noqa: E402

from app.ui_nicegui.services.pipeline_service import (  # noqa: E402
    PipelineService,
    load_config,
    patch_month,
)
from app.ui_nicegui.pages import (  # noqa: E402
    dashboard,
    download,
    logs,
    settings,
    transform_page,
    validation,
)

# ---------------------------------------------------------------------------
# Global app state (per-browser-session via storage.user)
# ---------------------------------------------------------------------------

_DEFAULT_PAGE = "dashboard"


def _nav_link(label: str, page_key: str, icon: str) -> None:
    """Render a sidebar navigation link."""
    def _go():
        ui.navigate.to(f"/{page_key}")

    ui.button(label, icon=icon, on_click=_go).props(
        "flat align=left no-caps"
    ).classes("w-full text-left justify-start text-sm")


def _shared_layout() -> tuple[dict[str, Any], PipelineService]:
    """Render shared header + sidebar. Returns (config, svc)."""
    # Load config — errors are surfaced inline
    try:
        config: dict[str, Any] = load_config()
    except Exception as exc:
        config = {"_error": str(exc), "month": "", "paths": {}, "company": "—", "download_sources": {}}

    svc = PipelineService()

    with ui.header(elevated=True).classes("bg-blue-700 text-white items-center"):
        ui.label("📊 Reporting Automation").classes("text-lg font-bold")
        ui.space()
        month = config.get("month", "—")
        ui.badge(month, color="white").classes("text-blue-700 font-semibold px-3 py-1")
        company = config.get("company", "")
        if company:
            ui.label(company).classes("text-sm opacity-80 ml-2")

    with ui.left_drawer(fixed=True).classes("bg-gray-50 border-r gap-1 py-4 px-2"):
        ui.label("Navigation").classes("text-xs font-bold uppercase text-gray-400 px-3 mb-1")
        _nav_link("Dashboard",  "dashboard",  "dashboard")
        _nav_link("Settings",   "settings",   "settings")
        _nav_link("Download",   "download",   "cloud_download")
        _nav_link("Validation", "validation", "verified")
        _nav_link("Transform",  "transform",  "storage")
        _nav_link("Logs",       "logs",       "article")
        ui.separator().classes("my-2")
        ui.label("Pipeline").classes("text-xs font-bold uppercase text-gray-400 px-3 mb-1")

        if "_error" in config:
            ui.label(f"Config error: {config['_error']}").classes(
                "text-red-600 text-xs px-3 py-1 bg-red-50 rounded"
            )

    return config, svc


# ---------------------------------------------------------------------------
# Page routes
# ---------------------------------------------------------------------------

@ui.page("/")
@ui.page("/dashboard")
def page_dashboard() -> None:
    config, svc = _shared_layout()
    with ui.column().classes("w-full max-w-5xl mx-auto p-4"):
        dashboard.render(config, svc)


@ui.page("/settings")
def page_settings(request: Request) -> None:
    config, svc = _shared_layout()

    def _on_month_change(new_month: str) -> None:
        try:
            new_month = new_month.strip()
            if not new_month:
                return
            ui.navigate.to(f"/settings?month={new_month}")
            ui.notify(f"Month set to {new_month}. Navigating…", type="positive")
        except Exception as exc:
            ui.notify(f"Error: {exc}", type="negative")

    month_param = request.query_params.get("month", "")
    if month_param:
        try:
            config = patch_month(config, month_param)
        except Exception:
            pass

    with ui.column().classes("w-full max-w-5xl mx-auto p-4"):
        settings.render(config, svc, _on_month_change)


@ui.page("/download")
def page_download() -> None:
    config, svc = _shared_layout()
    with ui.column().classes("w-full max-w-5xl mx-auto p-4"):
        download.render(config, svc)


@ui.page("/validation")
def page_validation() -> None:
    config, svc = _shared_layout()
    with ui.column().classes("w-full max-w-5xl mx-auto p-4"):
        validation.render(config, svc)


@ui.page("/transform")
def page_transform() -> None:
    config, svc = _shared_layout()
    with ui.column().classes("w-full max-w-5xl mx-auto p-4"):
        transform_page.render(config, svc)


@ui.page("/logs")
def page_logs() -> None:
    config, svc = _shared_layout()
    with ui.column().classes("w-full max-w-5xl mx-auto p-4"):
        logs.render(config, svc)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    ui.run(
        title="Reporting Automation",
        host="127.0.0.1",
        port=8080,
        reload=False,
        show=True,
        favicon="📊",
    )


if __name__ in {"__main__", "__mp_main__"}:
    main()
