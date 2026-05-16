"""Transform / Database page — run pipeline and inspect DuckDB output."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import streamlit as st

from src.ui.components.status import section_header, show_pipeline_result, warning_banner
from src.ui.services.pipeline_runner import PipelineRunner

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent


def render(config: dict[str, Any]) -> None:
    section_header(
        "Transform / Database",
        "Run the pipeline, finalize months, manage the reporting DB, and inspect DuckDB tables.",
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
    st.caption(
        "Copies the latest curated output into `data/finalized/YYYY/MM/` and records the month "
        "as complete. Finalized data is used as the authoritative source for the reporting DB."
    )

    dry_run_fin = st.checkbox("Dry run (finalize)", value=False, key="fin_dry")

    if not month:
        st.warning("Select a reporting month first.")
    else:
        has_curated = _has_curated_output(config)
        is_fin = _is_month_finalized(config)

        if is_fin:
            st.info(f"Month **{month}** is already finalized. Clicking Finalize will re-finalize from the latest curated run.")
        if not has_curated:
            st.warning(
                f"No curated pipeline output detected for **{month}** — "
                "if the full pipeline hasn't been run yet, finalize will fail."
            )

        if not st.session_state.get("finalize_confirm"):
            if st.button("Finalize Month", key="finalize_btn"):
                st.session_state["finalize_confirm"] = True
                st.rerun()
        else:
            extra = " This will overwrite existing finalized data." if is_fin else ""
            st.warning(
                f"Copy curated output for **{month}** to `data/finalized/`.{extra}"
            )
            c1, c2 = st.columns(2)
            if c1.button("Yes, finalize", type="primary", key="finalize_yes"):
                st.session_state["finalize_confirm"] = False
                with st.spinner(f"Finalizing {month}…"):
                    result = runner.run_finalize(month, dry_run=dry_run_fin)
                show_pipeline_result(result)
                if result.success:
                    st.success(f"Month {month} finalized. Reporting DB was rebuilt automatically.")
            if c2.button("Cancel", key="finalize_cancel"):
                st.session_state["finalize_confirm"] = False
                st.rerun()

    st.divider()

    # ------------------------------------------------------------------ #
    # Clear Finalization
    # ------------------------------------------------------------------ #
    st.subheader("Clear Finalization")
    st.caption(
        "Removes finalized data for a month, reverting it to un-finalized state. "
        "Use this when you need to re-run and re-finalize with corrected data. "
        "The curated pipeline output in `data/curated/` is **not** affected."
    )

    if not month:
        st.warning("Select a reporting month first.")
    else:
        is_fin_clr = _is_month_finalized(config)
        if not is_fin_clr:
            st.info(f"Month **{month}** is not currently finalized — nothing to clear.")
        else:
            fin_dir = paths.get("finalized_month_dir", f"data/finalized/{month.replace('-', '/')}")
            if not st.session_state.get("clear_fin_confirm"):
                if st.button("Clear Finalization", key="clear_fin_btn"):
                    st.session_state["clear_fin_confirm"] = True
                    st.rerun()
            else:
                st.error(
                    f"This will **permanently delete** `{fin_dir}`. "
                    "The month will return to un-finalized state."
                )
                c1, c2 = st.columns(2)
                if c1.button("Yes, clear finalization", type="primary", key="clear_fin_yes"):
                    st.session_state["clear_fin_confirm"] = False
                    with st.spinner(f"Clearing finalization for {month}…"):
                        result = runner.run_clear_finalize(month)
                    show_pipeline_result(result)
                    if result.success:
                        st.warning(
                            f"Finalization cleared for {month}. "
                            "Use **Rebuild** in the Reporting Database section below to update the DB."
                        )
                if c2.button("Cancel", key="clear_fin_cancel"):
                    st.session_state["clear_fin_confirm"] = False
                    st.rerun()

    st.divider()

    # ------------------------------------------------------------------ #
    # Reporting Database (YTD)
    # ------------------------------------------------------------------ #
    st.subheader("Reporting Database (YTD)")
    st.caption(
        "Builds `data/reporting/reporting.db` from finalized months (and curated fallback). "
        "Use **Full Rebuild** to recreate from scratch, or **Update this month** for an incremental "
        "refresh after running or finalizing a single month."
    )

    _show_reporting_db_section(config, paths)

    st.divider()

    # ------------------------------------------------------------------ #
    # DuckDB inspection
    # ------------------------------------------------------------------ #
    st.subheader("DuckDB Table Inspector")
    _inspect_duckdb(config, paths)


# ── Pre-check helpers ─────────────────────────────────────────────────────────

_CURATED_PARQUETS = ("mart_sqldb.parquet", "curated_revenue.parquet", "curated_backlog.parquet")


def _has_curated_output(config: dict) -> bool:
    """Return True if the selected month has at least one curated pipeline run with parquet output."""
    month = config.get("month", "")
    if not month:
        return False
    paths = config.get("paths", {})
    year, month_num = month.split("-")
    curated_root = Path(paths.get("curated_root", "data/curated"))
    if not curated_root.is_absolute():
        from src.ui.services.config_service import get_project_root
        curated_root = get_project_root() / curated_root
    month_dir = curated_root / year / month_num
    if not month_dir.exists():
        return False
    try:
        return any(
            any((vdir / p).is_file() for p in _CURATED_PARQUETS)
            for vdir in month_dir.iterdir()
            if vdir.is_dir() and vdir.name.startswith("v")
        )
    except OSError:
        return False


def _is_month_finalized(config: dict) -> bool:
    """Return True if the selected month has finalized data (finalized_meta.json exists)."""
    fin_dir = config.get("paths", {}).get("finalized_month_dir", "")
    if not fin_dir:
        return False
    p = Path(fin_dir)
    if not p.is_absolute():
        from src.ui.services.config_service import get_project_root
        p = get_project_root() / p
    return (p / "finalized_meta.json").exists()


# ── Reporting DB section ──────────────────────────────────────────────────────

def _show_reporting_db_section(config: dict[str, Any], paths: dict) -> None:
    from src.ui.services.config_service import _project_cwd, get_project_root

    project_root = get_project_root()
    raw_db = paths.get("reporting_db", "data/reporting/reporting.db")
    rdb_path = Path(raw_db) if Path(raw_db).is_absolute() else project_root / raw_db

    # Status row
    if rdb_path.exists():
        try:
            import duckdb
            con = duckdb.connect(str(rdb_path), read_only=True)
            try:
                row = con.execute(
                    "SELECT built_at, months_loaded, total_revenue_rows, latest_month "
                    "FROM reporting_db_meta LIMIT 1"
                ).fetchone()
            finally:
                con.close()
            if row:
                built_at, months_loaded, total_rows, latest_month = row
                built_str = str(built_at)[:16] if built_at else "—"
                lm = str(latest_month) if latest_month else "—"
                if len(lm) == 6:
                    lm = f"{lm[:4]}-{lm[4:]}"
                st.info(
                    f"**reporting.db** — {months_loaded or 0} months loaded · "
                    f"{int(total_rows or 0):,} revenue rows · latest month: **{lm}** · "
                    f"built {built_str}"
                )
            else:
                st.warning("reporting.db exists but has no metadata (run Rebuild).")
        except Exception as exc:
            st.warning(f"Could not read reporting.db: {exc}")
    else:
        st.warning(
            "**reporting.db not found.** Click **Full Rebuild** to create it from all available months."
        )

    month = config.get("month", "")

    c1, c2, c3 = st.columns(3)

    with c1:
        if st.button(
            "🔨 Full Rebuild",
            use_container_width=True,
            help="Delete and recreate reporting.db from all months (ytd_start → report month).",
        ):
            with st.spinner("Rebuilding reporting.db from scratch…"):
                try:
                    from src.reporting_db import build_reporting_db
                    with _project_cwd():
                        build_reporting_db(config)
                    st.success("Reporting DB rebuilt.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Rebuild failed: {exc}")

    with c2:
        help_text = (
            f"Re-insert only {month} into the existing DB (or build fresh if DB missing)."
            if month else "Select a month first."
        )
        if st.button(
            f"🔄 Update {month or '—'} only",
            use_container_width=True,
            disabled=not month,
            help=help_text,
        ):
            with st.spinner(f"Updating reporting.db for {month}…"):
                try:
                    from src.reporting_db import build_reporting_db
                    with _project_cwd():
                        build_reporting_db(config, include_months=[month])
                    st.success(f"Month {month} updated in reporting.db.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Update failed: {exc}")

    with c3:
        st.caption(f"DB path: `{rdb_path}`")


# ── DuckDB inspector ──────────────────────────────────────────────────────────

def _inspect_duckdb(config: dict[str, Any], paths: dict) -> None:
    """Show available DuckDB tables and sample rows."""
    try:
        import duckdb
    except ImportError:
        st.warning("DuckDB is not installed.")
        return

    # Configurable search root (defaults to ./data)
    default_search = str(PROJECT_ROOT / "data")
    search_root_input = st.text_input(
        "Search directory for .db / .duckdb files",
        value=default_search,
        help="Absolute path or relative to project root. Searches recursively.",
    )
    search_root = (
        Path(search_root_input)
        if Path(search_root_input).is_absolute()
        else PROJECT_ROOT / search_root_input
    )

    db_files: list[Path] = []
    if search_root.exists():
        db_files.extend(search_root.rglob("*.db"))
        db_files.extend(search_root.rglob("*.duckdb"))

    db_files = sorted({f.resolve() for f in db_files})

    if not db_files:
        st.info(f"No DuckDB files found under `{search_root}`.")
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
