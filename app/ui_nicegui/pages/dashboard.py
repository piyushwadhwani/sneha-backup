"""Dashboard page — project status overview."""
from __future__ import annotations

from typing import Any

from nicegui import ui

from app.ui_nicegui.services.pipeline_service import (
    FolderStatus,
    PipelineService,
    get_folder_statuses,
    get_sqlmesh_db_path,
)


def render(config: dict[str, Any], svc: PipelineService) -> None:
    month = config.get("month", "—")
    company = config.get("company", "—")

    with ui.column().classes("w-full gap-4"):
        # Header row
        with ui.row().classes("w-full items-center gap-4"):
            ui.label("Dashboard").classes("text-2xl font-bold")
            ui.badge(month, color="blue").classes("text-sm px-3 py-1")

        ui.label(f"Company: {company}").classes("text-gray-500")
        ui.separator()

        # Status cards row
        manifest = svc.get_last_manifest(config)
        promote_log = svc.get_promote_log(config)

        with ui.row().classes("w-full flex-wrap gap-4"):
            _status_card(
                "Reporting Month",
                month,
                "calendar_month",
                "blue",
            )
            _status_card(
                "Last Run",
                _format_manifest(manifest),
                "check_circle",
                "green" if manifest else "grey",
            )
            _status_card(
                "Promoted",
                _format_promote(promote_log),
                "upload_file",
                "green" if promote_log else "orange",
            )
            db_path = get_sqlmesh_db_path(config)
            _status_card(
                "Transform DB",
                db_path.name if db_path else "Not built",
                "storage",
                "green" if db_path else "grey",
            )

        ui.separator()

        # Folder status table
        ui.label("Folder Status").classes("text-lg font-semibold")
        folder_statuses = get_folder_statuses(config)
        _folder_table(folder_statuses)

        ui.separator()

        # Quick-action buttons
        ui.label("Quick Actions").classes("text-lg font-semibold")
        with ui.row().classes("gap-2 flex-wrap"):
            ui.button(
                "Validate Inputs",
                icon="verified",
                on_click=lambda: _quick_validate(month, svc),
            ).props("color=primary outline")

            ui.button(
                "Run Full Pipeline",
                icon="play_arrow",
                on_click=lambda: _quick_run(month, svc),
            ).props("color=positive")

        ui.separator()

        # Run history table
        ui.label("Recent Runs").classes("text-lg font-semibold")
        history = svc.get_run_history(config)
        if history:
            cols = [
                {"name": "version",     "label": "Version",     "field": "version"},
                {"name": "run_at",      "label": "Run At",      "field": "run_at"},
                {"name": "revenue",     "label": "Revenue",     "field": "revenue"},
                {"name": "ytd_revenue", "label": "YTD Revenue", "field": "ytd_revenue"},
            ]
            rows = [
                {
                    "version":     r["version"],
                    "run_at":      r["run_at"],
                    "revenue":     f"{r['revenue']:,.0f}",
                    "ytd_revenue": f"{r['ytd_revenue']:,.0f}",
                }
                for r in history
            ]
            ui.table(columns=cols, rows=rows, row_key="version").classes("w-full")
        else:
            ui.label("No runs yet for this month.").classes("text-gray-500 italic")


def _status_card(title: str, value: str, icon: str, color: str) -> None:
    with ui.card().classes("min-w-40 flex-1"):
        with ui.row().classes("items-center gap-2"):
            ui.icon(icon, color=color).classes("text-2xl")
            ui.label(title).classes("text-sm text-gray-500 uppercase tracking-wide")
        ui.label(value).classes("text-base font-medium mt-1 break-words")


def _folder_table(statuses: list[FolderStatus]) -> None:
    cols = [
        {"name": "name",   "label": "Folder",  "field": "name"},
        {"name": "status", "label": "Status",  "field": "status"},
        {"name": "files",  "label": "Files",   "field": "files"},
        {"name": "path",   "label": "Path",    "field": "path"},
    ]
    rows = [
        {
            "name":   s.name,
            "status": "✓ Exists" if s.exists else "✗ Missing",
            "files":  str(s.file_count) if s.exists else "—",
            "path":   s.path or "—",
        }
        for s in statuses
    ]
    ui.table(columns=cols, rows=rows, row_key="name").classes("w-full text-sm")


def _format_manifest(manifest: dict | None) -> str:
    if not manifest:
        return "No runs yet"
    ver = manifest.get("run_version", "?")
    ts = (manifest.get("run_timestamp") or "")[:16]
    rev = manifest.get("control_totals", {}).get("month_revenue", 0) or 0
    return f"v{ver}  {ts}  ${rev:,.0f}"


def _format_promote(log: dict | None) -> str:
    if not log:
        return "Not promoted"
    pn = log.get("promote_number", "?")
    ts = (log.get("promoted_at") or "")[:16]
    return f"#{pn}  {ts}"


def _quick_validate(month: str, svc: PipelineService) -> None:
    with ui.dialog() as dlg, ui.card().classes("w-2/3"):
        ui.label("Validation").classes("text-lg font-bold")
        spinner = ui.spinner(size="lg")
        out = ui.label("Running…").classes("text-sm font-mono whitespace-pre-wrap")
        dlg.open()

        result = svc.run_validation(month)
        spinner.set_visibility(False)
        color = "text-green-700" if result.success else "text-red-700"
        out.text = result.combined_output or ("Passed" if result.success else result.error_message or "Failed")
        out.classes(color)
        ui.button("Close", on_click=dlg.close)


def _quick_run(month: str, svc: PipelineService) -> None:
    with ui.dialog() as dlg, ui.card().classes("w-2/3"):
        ui.label("Run Full Pipeline").classes("text-lg font-bold")
        ui.label(f"Month: {month}").classes("text-gray-500")

        confirmed = {"value": False}

        def _confirm() -> None:
            confirmed["value"] = True
            dlg.close()

        with ui.row().classes("gap-2 mt-4"):
            ui.button("Run", on_click=_confirm).props("color=positive")
            ui.button("Cancel", on_click=dlg.close).props("flat")
        dlg.open()

    if confirmed["value"]:
        with ui.dialog() as dlg2, ui.card().classes("w-2/3"):
            ui.label("Pipeline Running…").classes("text-lg font-bold")
            spinner = ui.spinner(size="lg")
            out = ui.label("").classes("text-sm font-mono whitespace-pre-wrap")
            dlg2.open()

            result = svc.run_pipeline(month)
            spinner.set_visibility(False)
            color = "text-green-700" if result.success else "text-red-700"
            out.text = result.combined_output or (
                f"Completed in {result.elapsed_seconds}s"
                if result.success else result.error_message or "Failed"
            )
            out.classes(color)
            ui.button("Close", on_click=dlg2.close)
