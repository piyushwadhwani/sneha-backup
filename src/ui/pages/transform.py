"""Transform / Database page — run pipeline and inspect DuckDB output."""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import streamlit as st

from src.ui.components.status import section_header, show_pipeline_result, warning_banner
from src.ui.services.pipeline_runner import PipelineRunner

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent


def render(config: dict[str, Any]) -> None:
    section_header(
        "Transform / Database",
        "Run the pipeline, inspect DuckDB tables, and manage SQLMesh transforms.",
    )

    month = config.get("month", "")
    paths = config.get("paths", {})
    runner = PipelineRunner()

    # ------------------------------------------------------------------ #
    # Full pipeline run
    # ------------------------------------------------------------------ #
    st.subheader("Full Pipeline Run")
    st.caption("Runs: Snapshot → Validate → Transform → Export → Report → Manifest")

    col1, col2 = st.columns(2)
    with col1:
        skip_snapshot = st.checkbox("Skip mapping snapshot (reuse existing)", value=False)
        overwrite = st.checkbox(
            "Overwrite existing snapshot",
            value=False,
            help=(
                "Enable if the pipeline gets stuck asking 'Overwrite existing snapshot?'. "
                "Safe to use when re-running the same month."
            ),
        )
        dry_run = st.checkbox("Dry run", value=False)
    with col2:
        st.caption(
            "**Version auto-increment**: each run creates a new vN folder. "
            "Re-running the same month will increment to v2, v3, etc."
        )

    from src.ui.services.file_service import read_promote_log
    promote_log = read_promote_log(config)
    if not promote_log:
        warning_banner("Promote log not found — files may not have been promoted yet.")

    if not month:
        st.warning("No reporting month selected.")
    elif st.button("Run Full Pipeline", type="primary"):
        with st.spinner(f"Running pipeline for {month}… (may take several minutes)"):
            result = runner.run_pipeline(month, skip_snapshot=skip_snapshot, overwrite=overwrite, dry_run=dry_run)
        show_pipeline_result(result)
        if result.success:
            st.balloons()

    st.divider()

    # ------------------------------------------------------------------ #
    # Finalize
    # ------------------------------------------------------------------ #
    st.subheader("Finalize Month")
    st.caption("Marks this month as final. Creates a finalized snapshot in the curated output.")

    dry_run_fin = st.checkbox("Dry run (finalize)", value=False, key="fin_dry")
    if st.button("Finalize", disabled=not month):
        confirm = st.warning(
            f"This will finalize **{month}**. Are you sure?"
        )
        st.button(
            "Yes, finalize",
            key="finalize_confirm",
            on_click=_do_finalize,
            args=(runner, month, dry_run_fin),
        )

    st.divider()

    # ------------------------------------------------------------------ #
    # DuckDB inspection
    # ------------------------------------------------------------------ #
    st.subheader("DuckDB Table Inspector")
    _inspect_duckdb(config, paths)


def _do_finalize(runner: PipelineRunner, month: str, dry_run: bool) -> None:
    with st.spinner("Finalizing…"):
        result = runner.run_finalize(month, dry_run=dry_run)
    show_pipeline_result(result)


def _inspect_duckdb(config: dict[str, Any], paths: dict) -> None:
    """Show available DuckDB tables and sample rows."""
    try:
        import duckdb
    except ImportError:
        st.warning("DuckDB is not installed.")
        return

    # Look for any .db or .duckdb files under the transform/curated paths
    search_dirs = [
        paths.get("curated_version_dir", ""),
        paths.get("transform_root", "data/transform"),
        str(PROJECT_ROOT / "data"),
        str(PROJECT_ROOT),
    ]
    db_files: list[Path] = []
    for d in search_dirs:
        if d and Path(d).exists():
            db_files.extend(Path(d).rglob("*.db"))
            db_files.extend(Path(d).rglob("*.duckdb"))

    # Resolve all paths to absolute so relative_to() works on any platform /
    # working directory (including OneDrive paths with spaces).
    db_files = sorted({f.resolve() for f in db_files})

    if not db_files:
        st.info("No DuckDB database files found under the data directories.")
        return

    def _display_label(f: Path) -> str:
        try:
            return str(f.relative_to(PROJECT_ROOT))
        except ValueError:
            return str(f)

    db_options = {_display_label(f): str(f) for f in db_files}
    selected_db_label = st.selectbox("Select DuckDB file", list(db_options.keys()))
    selected_db = db_options[selected_db_label]

    try:
        con = duckdb.connect(selected_db, read_only=True)
        tables = con.execute("SHOW TABLES").fetchall()
        table_names = [t[0] for t in tables]
        con.close()
    except Exception as exc:
        st.error(f"Could not open database: {exc}")
        return

    if not table_names:
        st.info("No tables found in this database.")
        return

    st.caption(f"Found {len(table_names)} table(s)")
    selected_table = st.selectbox("Select table", table_names)

    col1, col2 = st.columns([2, 1])
    with col1:
        n_rows = st.number_input("Preview rows", min_value=5, max_value=500, value=20, step=10)
    with col2:
        if st.button("Load preview"):
            try:
                con = duckdb.connect(selected_db, read_only=True)
                count = con.execute(f'SELECT COUNT(*) FROM "{selected_table}"').fetchone()[0]
                df = con.execute(f'SELECT * FROM "{selected_table}" LIMIT {n_rows}').df()
                con.close()
                st.caption(f"Table **{selected_table}** — {count:,} rows total")
                st.dataframe(df, use_container_width=True)
            except Exception as exc:
                st.error(f"Query failed: {exc}")
