"""Advanced / Developer page — environment info, SQL console, CLI wrappers."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import streamlit as st

from src.ui.components.status import section_header, show_pipeline_result, warning_banner
from src.ui.services.pipeline_runner import PipelineRunner

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent


def render(config: dict[str, Any]) -> None:
    section_header(
        "Advanced / Developer",
        "Environment info, read-only SQL console, and CLI wrappers.",
    )

    warning_banner(
        "<strong>Advanced section.</strong> These tools are intended for developers "
        "and pipeline administrators. Finance users should use the other pages."
    )

    tab_env, tab_sql, tab_cli = st.tabs(["Environment", "SQL Console", "CLI Wrappers"])

    # ------------------------------------------------------------------ #
    # Tab 1: Environment info
    # ------------------------------------------------------------------ #
    with tab_env:
        st.subheader("Environment Info")

        env_rows = [
            {"Key": "Python version", "Value": sys.version.split()[0]},
            {"Key": "Python executable", "Value": sys.executable},
            {"Key": "Project root", "Value": str(PROJECT_ROOT)},
            {"Key": "Platform", "Value": sys.platform},
        ]

        # Package versions
        packages = ["streamlit", "duckdb", "polars", "openpyxl", "click", "sqlmesh", "playwright"]
        for pkg in packages:
            try:
                mod = __import__(pkg)
                ver = getattr(mod, "__version__", "?")
            except ImportError:
                ver = "not installed"
            env_rows.append({"Key": f"pkg: {pkg}", "Value": ver})

        # Playwright browsers
        try:
            result = subprocess.run(
                [sys.executable, "-m", "playwright", "install", "--dry-run"],
                capture_output=True, text=True, cwd=str(PROJECT_ROOT), timeout=10,
            )
            pw_status = "Available" if result.returncode == 0 else "May need install"
        except Exception:
            pw_status = "Unknown"
        env_rows.append({"Key": "Playwright browsers", "Value": pw_status})

        st.dataframe(env_rows, use_container_width=True, hide_index=True)

        st.divider()
        st.subheader("Config Paths")
        paths = config.get("paths", {})
        path_rows = [{"Key": k, "Value": str(v)} for k, v in sorted(paths.items())]
        st.dataframe(path_rows, use_container_width=True, hide_index=True)

    # ------------------------------------------------------------------ #
    # Tab 2: Read-only SQL console
    # ------------------------------------------------------------------ #
    with tab_sql:
        st.subheader("Read-Only SQL Console")
        warning_banner("Queries are executed <strong>read-only</strong> against a DuckDB database file.")

        try:
            import duckdb
        except ImportError:
            st.error("DuckDB is not installed.")
            return

        # Find DB files
        db_files: list[Path] = []
        for pattern in ["*.db", "*.duckdb"]:
            db_files.extend((PROJECT_ROOT / "data").rglob(pattern))
        db_files = sorted(set(db_files))

        if not db_files:
            st.info("No DuckDB database files found.")
        else:
            # Resolve to absolute before relative_to() — avoids ValueError when
            # a search_dir was relative (e.g. "data/transform" without a cwd guarantee).
            db_files = sorted({f.resolve() for f in db_files})

            def _label(f: Path) -> str:
                try:
                    return str(f.relative_to(PROJECT_ROOT))
                except ValueError:
                    return str(f)

            db_options = {_label(f): str(f) for f in db_files}
            sel_label = st.selectbox("Database", list(db_options.keys()), key="adv_db")
            sel_path = db_options[sel_label]

            sql_query = st.text_area(
                "SQL Query (read-only)",
                value="SELECT * FROM information_schema.tables LIMIT 20",
                height=120,
                help="Only SELECT statements are allowed.",
            )

            if st.button("Run Query"):
                query = sql_query.strip()
                upper = query.upper().lstrip()
                if not upper.startswith("SELECT") and not upper.startswith("SHOW") and not upper.startswith("DESCRIBE") and not upper.startswith("PRAGMA"):
                    st.error("Only SELECT / SHOW / DESCRIBE / PRAGMA queries are allowed.")
                else:
                    try:
                        con = duckdb.connect(sel_path, read_only=True)
                        df = con.execute(query).df()
                        con.close()
                        st.dataframe(df, use_container_width=True)
                        st.caption(f"{len(df):,} row(s) returned")
                    except Exception as exc:
                        st.error(f"Query error: {exc}")

    # ------------------------------------------------------------------ #
    # Tab 3: CLI wrappers
    # ------------------------------------------------------------------ #
    with tab_cli:
        st.subheader("CLI Command Wrappers")
        st.caption("Run existing CLI commands directly. Output is shown below.")

        runner = PipelineRunner()
        month = config.get("month", "")

        commands = {
            "config validate": ("Validate config file", lambda: runner.validate_config()),
            "config show": ("Show resolved config", lambda: runner.show_config()),
            "status": (f"Show run history for {month}", lambda: _run_status(month)),
        }

        for cmd_key, (label, fn) in commands.items():
            if st.button(label, key=f"cli_{cmd_key.replace(' ', '_')}"):
                with st.spinner(f"Running: {cmd_key}…"):
                    result = fn()
                show_pipeline_result(result)


def _run_status(month: str) -> Any:
    from src.ui.services.pipeline_runner import _run_cli
    if not month:
        from src.ui.services.pipeline_runner import PipelineResult
        from datetime import datetime
        return PipelineResult("status", False, datetime.now(), datetime.now(), 0.0,
                              error_message="No month selected.")
    return _run_cli(["status", "--month", month], timeout=30)
