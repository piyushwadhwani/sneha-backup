"""Settings page — month selection, config paths, mapping file locations."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

from nicegui import ui

from app.ui_nicegui.services.pipeline_service import PipelineService, _PROJECT_ROOT


def render(config: dict[str, Any], svc: PipelineService, on_month_change) -> None:
    month = config.get("month", "")
    paths = config.get("paths", {})
    transform_cfg = config.get("transform", {})

    with ui.column().classes("w-full gap-4"):
        ui.label("Settings").classes("text-2xl font-bold")
        ui.separator()

        # Month selection
        ui.label("Reporting Month").classes("text-lg font-semibold")
        ui.label(
            "The reporting month is read from config/settings.xlsx. "
            "Override it here for this session only."
        ).classes("text-sm text-gray-500")

        with ui.row().classes("items-center gap-3"):
            month_input = ui.input(
                "Month (YYYY-MM)",
                value=month,
                placeholder="2026-04",
            ).classes("w-40")
            ui.button(
                "Apply",
                on_click=lambda: on_month_change(month_input.value),
            ).props("color=primary outline")

        ui.separator()

        # Transform parameters
        ui.label("Transform Parameters").classes("text-lg font-semibold")
        _kv_table([
            ("FX Rate (non-reporting)", str(transform_cfg.get("fx_rate", "—"))),
            ("Excel Data Sheet",        str(transform_cfg.get("excel_data_sheet", "—"))),
        ])

        ui.separator()

        # Configured paths
        ui.label("Configured Paths").classes("text-lg font-semibold")
        path_rows = [
            (k, str(v))
            for k, v in sorted(paths.items())
            if v and k not in ("log_path",)
        ]
        _kv_table(path_rows)

        ui.separator()

        # Mapping file locations
        ui.label("Mapping Files (current)").classes("text-lg font-semibold")
        mappings_dir = Path(paths.get("mappings_current", "mappings/current"))
        if not mappings_dir.is_absolute():
            mappings_dir = _PROJECT_ROOT / mappings_dir

        mapping_files = [
            "customer_mapping.xlsx",
            "account_mapping.xlsx",
            "item_mapping.xlsx",
            "site_mapping.xlsx",
            "ItemGroupMapping.xlsx",
            "BillToExclude.xlsx",
            "item_cost_lookup.xlsx",
        ]
        rows = []
        for fname in mapping_files:
            p = mappings_dir / fname
            rows.append((fname, "✓ Found" if p.exists() else "✗ Missing", str(mappings_dir)))
        _kv_table_3col(["File", "Status", "Directory"], rows)

        ui.separator()

        # Open folders
        ui.label("Open Folders").classes("text-lg font-semibold")
        with ui.row().classes("gap-2 flex-wrap"):
            for label, key in [
                ("Mappings",  "mappings_current"),
                ("Raw",       "raw_month_dir"),
                ("Output",    "output_version_dir"),
            ]:
                folder = paths.get(key, "")
                if folder:
                    ui.button(
                        label,
                        icon="folder_open",
                        on_click=lambda f=folder: _open_folder(f),
                    ).props("outline")

        ui.separator()

        # Config validate button
        ui.label("Config Validation").classes("text-lg font-semibold")
        ui.button(
            "Validate config/settings.xlsx",
            icon="verified",
            on_click=lambda: _validate_config(svc),
        ).props("color=primary outline")


def _kv_table(rows: list[tuple[str, str]]) -> None:
    cols = [
        {"name": "key",   "label": "Setting", "field": "key",   "align": "left"},
        {"name": "value", "label": "Value",   "field": "value", "align": "left"},
    ]
    data = [{"key": k, "value": v} for k, v in rows]
    ui.table(columns=cols, rows=data, row_key="key").classes("w-full text-sm")


def _kv_table_3col(headers: list[str], rows: list[tuple]) -> None:
    cols = [{"name": h.lower(), "label": h, "field": h.lower(), "align": "left"} for h in headers]
    data = [{h.lower(): v for h, v in zip(headers, row)} for row in rows]
    ui.table(columns=cols, rows=data, row_key=headers[0].lower()).classes("w-full text-sm")


def _open_folder(path: str) -> None:
    try:
        if sys.platform == "win32":
            subprocess.Popen(["explorer", path])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except OSError as exc:
        ui.notify(f"Could not open folder: {exc}", type="negative")


def _validate_config(svc: PipelineService) -> None:
    result = svc.validate_config()
    if result.success:
        ui.notify("Config is valid.", type="positive")
    else:
        ui.notify(result.error_message or "Config validation failed.", type="negative")
