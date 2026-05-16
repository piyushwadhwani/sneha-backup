"""Download page — run QAD downloads, show file status."""
from __future__ import annotations

from typing import Any

from nicegui import ui

from app.ui_nicegui.services.pipeline_service import PipelineService


def render(config: dict[str, Any], svc: PipelineService) -> None:
    month = config.get("month", "")
    sources = config.get("download_sources", {})

    with ui.column().classes("w-full gap-4"):
        ui.label("Download").classes("text-2xl font-bold")
        ui.label(
            "Download QAD source files into the raw_temp staging folder, "
            "then promote them to raw."
        ).classes("text-sm text-gray-500")
        ui.separator()

        if not month:
            ui.banner("Select a reporting month in Settings first.").props("rounded")
            return

        # Download sources overview
        ui.label("Configured Download Sources").classes("text-lg font-semibold")
        enabled_keys = [k for k, v in sources.items() if v.get("enabled")]
        if not enabled_keys:
            ui.label(
                "No download sources are enabled in config/settings.xlsx → Download Sources tab."
            ).classes("text-amber-600 italic")
        else:
            cols = [
                {"name": "key",    "label": "Source Key",  "field": "key"},
                {"name": "type",   "label": "Type",        "field": "type"},
                {"name": "file",   "label": "Dest File",   "field": "file"},
                {"name": "enabled","label": "Enabled",     "field": "enabled"},
            ]
            rows = [
                {
                    "key":     k,
                    "type":    v.get("source_type", "manual"),
                    "file":    v.get("dest_filename", "—"),
                    "enabled": "✓" if v.get("enabled") else "—",
                }
                for k, v in sources.items()
            ]
            ui.table(columns=cols, rows=rows, row_key="key").classes("w-full text-sm")

        ui.separator()

        # Download controls
        ui.label("Run Download").classes("text-lg font-semibold")
        with ui.row().classes("gap-2 flex-wrap"):
            ui.button(
                "Download All",
                icon="cloud_download",
                on_click=lambda: _run_download(month, None, svc),
            ).props("color=primary")
            for key in enabled_keys:
                ui.button(
                    key,
                    on_click=lambda k=key: _run_download(month, [k], svc),
                ).props("outline")

        ui.separator()

        # Promote
        ui.label("Promote to Raw").classes("text-lg font-semibold")
        ui.label(
            "After downloading, promote files from raw_temp to raw. "
            "This creates an immutable copy for the pipeline."
        ).classes("text-sm text-gray-500")
        ui.button(
            "Promote",
            icon="move_up",
            on_click=lambda: _run_promote(month, svc),
        ).props("color=secondary")

        ui.separator()

        # File status
        ui.label("Raw Temp Files").classes("text-lg font-semibold")
        _show_file_status(svc.get_raw_temp_files(config))

        ui.label("Raw (Promoted) Files").classes("text-lg font-semibold mt-2")
        _show_file_status(svc.get_raw_files(config))


def _show_file_status(files) -> None:
    if not files:
        ui.label("No files found.").classes("text-gray-500 italic")
        return
    cols = [
        {"name": "name",     "label": "File",     "field": "name"},
        {"name": "exists",   "label": "Exists",   "field": "exists"},
        {"name": "size",     "label": "Size (KB)", "field": "size"},
        {"name": "modified", "label": "Modified",  "field": "modified"},
    ]
    rows = [
        {
            "name":     f.name,
            "exists":   "✓" if f.exists else "✗",
            "size":     f"{f.size_kb:.1f}" if f.exists else "—",
            "modified": f.modified if f.exists else "—",
        }
        for f in files
    ]
    ui.table(columns=cols, rows=rows, row_key="name").classes("w-full text-sm")


def _run_download(month: str, jobs: list[str] | None, svc: PipelineService) -> None:
    label = ", ".join(jobs) if jobs else "all sources"
    with ui.dialog() as dlg, ui.card().classes("w-2/3"):
        ui.label(f"Downloading: {label}").classes("text-lg font-bold")
        spinner = ui.spinner(size="lg")
        out = ui.label("Running…").classes("text-sm font-mono whitespace-pre-wrap max-h-96 overflow-y-auto")
        dlg.open()

        result = svc.run_downloads(month, selected_jobs=jobs)
        spinner.set_visibility(False)
        color = "text-green-700" if result.success else "text-red-700"
        out.text = result.combined_output or (
            f"Done in {result.elapsed_seconds}s" if result.success else result.error_message or "Failed"
        )
        out.classes(color)
        ui.button("Close", on_click=dlg.close)


def _run_promote(month: str, svc: PipelineService) -> None:
    with ui.dialog() as dlg, ui.card().classes("w-2/3"):
        ui.label("Promoting files…").classes("text-lg font-bold")
        spinner = ui.spinner(size="lg")
        out = ui.label("Running…").classes("text-sm font-mono whitespace-pre-wrap max-h-96 overflow-y-auto")
        dlg.open()

        result = svc.run_promote(month)
        spinner.set_visibility(False)
        color = "text-green-700" if result.success else "text-red-700"
        out.text = result.combined_output or (
            "Promoted." if result.success else result.error_message or "Failed"
        )
        out.classes(color)
        ui.button("Close", on_click=dlg.close)
