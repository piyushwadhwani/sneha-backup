"""Validation page — validate required files and mapping snapshots."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from nicegui import ui

from app.ui_nicegui.services.pipeline_service import PipelineService, _PROJECT_ROOT


def render(config: dict[str, Any], svc: PipelineService) -> None:
    month = config.get("month", "")
    paths = config.get("paths", {})

    with ui.column().classes("w-full gap-4"):
        ui.label("Validation").classes("text-2xl font-bold")
        ui.label(
            "Check that all required source and mapping files exist before running the pipeline."
        ).classes("text-sm text-gray-500")
        ui.separator()

        if not month:
            ui.banner("Select a reporting month in Settings first.").props("rounded")
            return

        # Pre-flight file check (static — no subprocess)
        ui.label("Required File Status").classes("text-lg font-semibold")
        _static_file_check(config, paths)

        ui.separator()

        # Full validation via CLI
        ui.label("Run Full Validation").classes("text-lg font-semibold")
        ui.label(
            "Runs all validation checks including column schema, row counts, "
            "date ranges, and referential integrity against the mapping snapshot."
        ).classes("text-sm text-gray-500")

        result_box = ui.label("").classes("text-sm font-mono whitespace-pre-wrap max-h-96 overflow-y-auto hidden")

        def _run():
            result_box.text = "Running…"
            result_box.classes(remove="hidden")
            result = svc.run_validation(month)
            color = "text-green-700" if result.success else "text-red-700"
            result_box.text = result.combined_output or (
                "Validation passed." if result.success else result.error_message or "Validation failed."
            )
            result_box.classes(color)

        ui.button("Run Validation", icon="verified", on_click=_run).props("color=primary")
        result_box  # keep reference in scope

        ui.separator()

        # Mapping snapshot status
        ui.label("Mapping Snapshot").classes("text-lg font-semibold")
        snap_dir = Path(paths.get("snapshot_dir", ""))
        if not snap_dir.is_absolute():
            snap_dir = _PROJECT_ROOT / snap_dir
        _snapshot_status(snap_dir)


def _static_file_check(config: dict[str, Any], paths: dict) -> None:
    raw_dir = Path(paths.get("raw_month_dir", ""))
    if not raw_dir.is_absolute():
        raw_dir = _PROJECT_ROOT / raw_dir

    sources = config.get("download_sources", {})
    filenames = [
        v["dest_filename"]
        for v in sources.values()
        if v.get("enabled") and v.get("dest_filename")
    ]
    if not filenames:
        filenames = [
            paths.get("revenue_filename", "HSIOUSA_REVENUE.xlsx"),
            paths.get("backlog_filename", "HSIOUSA_BACKLOG.xlsx"),
            paths.get("gl_filename", "gl_transactions.xlsx"),
        ]

    cols = [
        {"name": "file",     "label": "File",     "field": "file"},
        {"name": "status",   "label": "Status",   "field": "status"},
        {"name": "size",     "label": "Size (KB)", "field": "size"},
        {"name": "modified", "label": "Modified",  "field": "modified"},
    ]
    rows = []
    for fname in filenames:
        p = raw_dir / fname
        if p.exists():
            stat = p.stat()
            from datetime import datetime
            mtime = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
            rows.append({
                "file":     fname,
                "status":   "✓ Found",
                "size":     f"{stat.st_size / 1024:.1f}",
                "modified": mtime,
            })
        else:
            rows.append({"file": fname, "status": "✗ Missing", "size": "—", "modified": "—"})

    ui.table(columns=cols, rows=rows, row_key="file").classes("w-full text-sm")


def _snapshot_status(snap_dir: Path) -> None:
    if not snap_dir.exists():
        ui.label(f"Snapshot directory does not exist: {snap_dir}").classes("text-amber-600 italic")
        ui.label("Run 'Snapshot Mappings' from the Transform page or the CLI.").classes("text-sm text-gray-500")
        return

    meta_file = snap_dir / "snapshot_meta.json"
    if meta_file.exists():
        import json
        try:
            with meta_file.open("r", encoding="utf-8") as fh:
                meta = json.load(fh)
            ts = meta.get("snapshot_timestamp", "unknown")
            file_count = len(meta.get("files", {}))
            ui.label(f"Snapshot taken: {ts}  ({file_count} files)").classes("text-green-700")
        except Exception as exc:
            ui.label(f"Could not read snapshot_meta.json: {exc}").classes("text-red-600")
    else:
        ui.label("Snapshot exists but no snapshot_meta.json found.").classes("text-amber-600")

    xlsx_files = list(snap_dir.glob("*.xlsx"))
    cols = [
        {"name": "file",   "label": "File",   "field": "file"},
        {"name": "size",   "label": "Size (KB)", "field": "size"},
    ]
    rows = [
        {
            "file": f.name,
            "size": f"{f.stat().st_size / 1024:.1f}",
        }
        for f in sorted(xlsx_files)
    ]
    if rows:
        ui.table(columns=cols, rows=rows, row_key="file").classes("w-full text-sm mt-2")
    else:
        ui.label("No .xlsx files in snapshot directory.").classes("text-gray-500 italic")
