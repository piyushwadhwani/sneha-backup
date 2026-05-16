"""Transform page — run SQLMesh pipeline, inspect DuckDB output."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from nicegui import ui

from app.ui_nicegui.services.pipeline_service import (
    PipelineService,
    _PROJECT_ROOT,
    get_sqlmesh_db_path,
)


def render(config: dict[str, Any], svc: PipelineService) -> None:
    month = config.get("month", "")

    with ui.column().classes("w-full gap-4"):
        ui.label("Transform / Database").classes("text-2xl font-bold")
        ui.label(
            "Run the SQLMesh transformation pipeline and inspect the DuckDB output database."
        ).classes("text-sm text-gray-500")
        ui.separator()

        if not month:
            ui.banner("Select a reporting month in Settings first.").props("rounded")
            return

        # Database status
        ui.label("SQLMesh Database").classes("text-lg font-semibold")
        db_path = get_sqlmesh_db_path(config)
        if db_path:
            ui.label(f"✓ Found: {db_path}").classes("text-green-700 text-sm font-mono")
        else:
            year, mon = month.split("-")
            expected = _PROJECT_ROOT / "data" / "transform" / year / mon / "sqlmesh.db"
            ui.label(f"✗ Not built yet: {expected}").classes("text-amber-600 text-sm font-mono")
            ui.label("Run the pipeline below to generate it.").classes("text-sm text-gray-500")

        ui.separator()

        # Pipeline actions
        ui.label("Pipeline Actions").classes("text-lg font-semibold")

        overwrite_toggle = ui.switch("Overwrite existing snapshot").classes("mb-1")
        ui.label(
            "Enable if the pipeline gets stuck on 'Overwrite existing snapshot?' — "
            "safe to use when re-running the same month."
        ).classes("text-xs text-gray-400 mb-2")

        with ui.row().classes("gap-2 flex-wrap"):
            ui.button(
                "Run Full Pipeline",
                icon="play_arrow",
                on_click=lambda: _run_pipeline(month, svc, skip_snapshot=False, overwrite=overwrite_toggle.value),
            ).props("color=positive")

            ui.button(
                "Re-run (skip snapshot)",
                icon="replay",
                on_click=lambda: _run_pipeline(month, svc, skip_snapshot=True, overwrite=overwrite_toggle.value),
            ).props("color=primary outline")

            ui.button(
                "Snapshot Mappings Only",
                icon="camera",
                on_click=lambda: _run_step(month, svc, "snapshot", overwrite=overwrite_toggle.value),
            ).props("outline")

            ui.button(
                "Finalize Month",
                icon="lock",
                on_click=lambda: _run_step(month, svc, "finalize"),
            ).props("color=secondary")

        ui.separator()

        # DuckDB table inspector
        ui.label("DuckDB Table Inspector").classes("text-lg font-semibold")
        if db_path:
            _duckdb_inspector(db_path)
        else:
            ui.label("Build the database first.").classes("text-gray-500 italic")

        ui.separator()

        # Curated table summary
        ui.label("Curated Table Summary").classes("text-lg font-semibold")
        if db_path:
            _curated_summary(db_path)
        else:
            ui.label("Build the database first.").classes("text-gray-500 italic")


def _run_pipeline(month: str, svc: PipelineService, skip_snapshot: bool, overwrite: bool = False) -> None:
    label = "Running full pipeline…" if not skip_snapshot else "Re-running pipeline (skip snapshot)…"
    if overwrite:
        label += " [overwrite=on]"
    with ui.dialog() as dlg, ui.card().classes("w-2/3"):
        ui.label(label).classes("text-lg font-bold")
        spinner = ui.spinner(size="lg")
        out = ui.label("").classes("text-sm font-mono whitespace-pre-wrap max-h-96 overflow-y-auto")
        dlg.open()

        result = svc.run_pipeline(month, skip_snapshot=skip_snapshot, overwrite=overwrite)
        spinner.set_visibility(False)
        color = "text-green-700" if result.success else "text-red-700"
        out.text = result.combined_output or (
            f"Done in {result.elapsed_seconds}s" if result.success else result.error_message or "Failed"
        )
        out.classes(color)
        ui.button("Close", on_click=dlg.close)


def _run_step(month: str, svc: PipelineService, step: str, overwrite: bool = False) -> None:
    with ui.dialog() as dlg, ui.card().classes("w-2/3"):
        ui.label(f"{step.title()}…").classes("text-lg font-bold")
        spinner = ui.spinner(size="lg")
        out = ui.label("").classes("text-sm font-mono whitespace-pre-wrap max-h-96 overflow-y-auto")
        dlg.open()

        if step == "snapshot":
            result = svc.run_snapshot(month, overwrite=overwrite)
        elif step == "finalize":
            result = svc.run_finalize(month)
        else:
            result = svc.run_validation(month)

        spinner.set_visibility(False)
        color = "text-green-700" if result.success else "text-red-700"
        out.text = result.combined_output or (
            "Done." if result.success else result.error_message or "Failed"
        )
        out.classes(color)
        ui.button("Close", on_click=dlg.close)


def _duckdb_inspector(db_path: Path) -> None:
    try:
        import duckdb
    except ImportError:
        ui.label("DuckDB is not installed.").classes("text-red-600")
        return

    try:
        con = duckdb.connect(str(db_path), read_only=True)
        tables = [t[0] for t in con.execute("SHOW TABLES").fetchall()]
        con.close()
    except Exception as exc:
        ui.label(f"Could not open database: {exc}").classes("text-red-600")
        return

    if not tables:
        ui.label("No tables found.").classes("text-gray-500 italic")
        return

    ui.label(f"{len(tables)} table(s) available").classes("text-sm text-gray-500")

    with ui.row().classes("items-center gap-3"):
        table_select = ui.select(
            tables,
            value=tables[0],
            label="Table",
        ).classes("w-64")
        n_rows = ui.number("Preview rows", value=20, min=5, max=500, step=10).classes("w-28")

    preview_card = ui.card().classes("w-full hidden")

    def _load():
        preview_card.classes(remove="hidden")
        preview_card.clear()
        with preview_card:
            try:
                con2 = duckdb.connect(str(db_path), read_only=True)
                count = con2.execute(f'SELECT COUNT(*) FROM "{table_select.value}"').fetchone()[0]
                rows = con2.execute(
                    f'SELECT * FROM "{table_select.value}" LIMIT {int(n_rows.value)}'
                ).fetchall()
                description = con2.description
                con2.close()

                col_names = [d[0] for d in description]
                ui.label(f"{table_select.value}: {count:,} rows total").classes("font-semibold text-sm")
                cols = [{"name": c, "label": c, "field": c} for c in col_names]
                data = [{c: str(r[i]) for i, c in enumerate(col_names)} for r in rows]
                ui.table(columns=cols, rows=data, row_key=col_names[0]).classes("w-full text-xs")
            except Exception as exc:
                ui.label(f"Query failed: {exc}").classes("text-red-600")

    ui.button("Load Preview", icon="table_view", on_click=_load).props("outline")


def _curated_summary(db_path: Path) -> None:
    try:
        import duckdb
    except ImportError:
        return

    curated = ["curated_revenue", "mart_sqldb", "curated_revenue_monthly", "curated_revenue_ytd"]
    try:
        con = duckdb.connect(str(db_path), read_only=True)
        all_tables = {t[0] for t in con.execute("SHOW TABLES").fetchall()}
        rows = []
        for t in curated:
            if t in all_tables:
                count = con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                rows.append({"table": t, "status": "✓ Present", "rows": f"{count:,}"})
            else:
                rows.append({"table": t, "status": "✗ Absent", "rows": "—"})
        con.close()
    except Exception as exc:
        ui.label(f"Could not inspect tables: {exc}").classes("text-red-600")
        return

    cols = [
        {"name": "table",  "label": "Table",  "field": "table"},
        {"name": "status", "label": "Status", "field": "status"},
        {"name": "rows",   "label": "Rows",   "field": "rows"},
    ]
    ui.table(columns=cols, rows=rows, row_key="table").classes("w-full text-sm")
