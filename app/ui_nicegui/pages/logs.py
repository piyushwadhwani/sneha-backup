"""Logs page — browse and view log files."""
from __future__ import annotations

from typing import Any

from nicegui import ui

from app.ui_nicegui.services.pipeline_service import PipelineService


def render(config: dict[str, Any], svc: PipelineService) -> None:
    with ui.column().classes("w-full gap-4"):
        ui.label("Logs").classes("text-2xl font-bold")
        ui.label("Browse and view pipeline log files.").classes("text-sm text-gray-500")
        ui.separator()

        log_files = svc.list_logs(limit=50)
        if not log_files:
            ui.label("No log files found.").classes("text-gray-500 italic")
            return

        cols = [
            {"name": "name",     "label": "File",     "field": "name"},
            {"name": "month",    "label": "Month",    "field": "month"},
            {"name": "version",  "label": "Version",  "field": "version"},
            {"name": "size",     "label": "Size (KB)", "field": "size"},
            {"name": "modified", "label": "Modified",  "field": "modified"},
        ]
        rows = [
            {
                "name":     lf.name,
                "month":    lf.month,
                "version":  lf.version,
                "size":     f"{lf.size_bytes / 1024:.1f}",
                "modified": lf.modified,
                "path":     lf.path,
            }
            for lf in log_files
        ]

        selected = {"path": log_files[0].path if log_files else ""}
        log_content = ui.label("").classes(
            "text-xs font-mono whitespace-pre-wrap max-h-screen overflow-y-auto "
            "bg-gray-50 p-3 border rounded w-full"
        )

        def _show_log(path: str) -> None:
            selected["path"] = path
            content = svc.read_log(path, n_lines=300)
            log_content.text = content

        def _on_select(e) -> None:
            if e.selection:
                _show_log(e.selection[0]["path"])

        table = ui.table(
            columns=cols,
            rows=rows,
            row_key="name",
            selection="single",
        ).classes("w-full text-sm")
        table.on("selection", _on_select)

        ui.button(
            "Refresh",
            icon="refresh",
            on_click=lambda: ui.notify("Refresh the page to reload logs."),
        ).props("outline flat")

        ui.separator()
        ui.label("Log Content").classes("text-lg font-semibold")

        with ui.row().classes("items-center gap-2 mb-2"):
            ui.button(
                "Load Selected Log",
                icon="article",
                on_click=lambda: _show_log(selected["path"]),
            ).props("outline")
            ui.label("(last 300 lines)").classes("text-sm text-gray-400")

        log_content
