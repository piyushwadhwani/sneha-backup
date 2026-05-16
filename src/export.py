from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

if __package__ in {None, ""}:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from src.utils import sha256_file
    from src.config_loader import load_settings
else:
    from .utils import sha256_file
    from .config_loader import load_settings


class ExportVersionConflictError(Exception):
    pass


class ExportIntegrityError(Exception):
    pass


@dataclass
class ExportResult:
    curated_dir: str
    readable_dir: str
    output_files: dict = field(default_factory=dict)   # table_name -> {parquet, csv, row_count, sha256, type}
    summary_files: dict = field(default_factory=dict)  # view_name -> csv_path
    total_rows_exported: int = 0


# mart_sqldb_original is the RAW per-month snapshot that finalize.py copies to
# data/finalized/YYYY/MM/mart_sqldb_original.parquet for use as a prior-month
# partition in future YTD builds.  mart_sqldb is the mis-ship-adjusted view —
# exported here so reports/notebooks can read the deferred shape directly from
# the curated dir without re-running SQLMesh.
_CURATED_TABLES = [
    "curated_revenue",
    "mart_sqldb",
    "mart_sqldb_original",
    "curated_backlog",
    "curated_gl",
]

# curated_revenue_ytd is now served by data/reporting/reporting.db (see reporting_db.py)
_YTD_TABLES: list[str] = []

_MONTHLY_SUMMARY_VIEWS = [
    "revenue_by_customer",
    "revenue_by_product",
    "revenue_by_region",
    "gl_summary",
]

_YTD_SUMMARY_VIEWS = [
    "ytd_revenue_by_customer",
    "ytd_revenue_by_product",
    "ytd_revenue_by_month",
    "ytd_gl_by_category",
]


def _view_exists(con, view_name: str) -> bool:
    rows = con.execute(
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = ?",
        [view_name],
    ).fetchone()
    return bool(rows and rows[0] > 0)


def run_export(transform_result, month: str, config: dict) -> ExportResult:
    curated_dir = config["paths"]["curated_version_dir"]
    readable_dir = config["paths"]["readable_version_dir"]

    # Version conflict check
    curated_path = Path(curated_dir)
    if curated_path.exists() and any(curated_path.glob("*.parquet")):
        run_version = config.get("run_version", "?")
        raise ExportVersionConflictError(
            f"Version v{run_version} already exists for {month}.\n"
            f"Set Run Version to 'auto' in settings.xlsx or increment it manually."
        )

    os.makedirs(curated_dir, exist_ok=True)
    os.makedirs(readable_dir, exist_ok=True)

    con = transform_result.con
    export_result = ExportResult(curated_dir=curated_dir, readable_dir=readable_dir)

    # Export curated tables — skip gracefully if a table was not built this run
    # (e.g. curated_backlog / curated_gl when those SQLMesh models are not active).
    for table in _CURATED_TABLES:
        if not _view_exists(con, table):
            continue
        base_name = table
        parquet_path = str(Path(curated_dir) / f"{base_name}.parquet")
        csv_path = str(Path(readable_dir) / f"{base_name}.csv")

        con.execute(f"COPY {table} TO '{parquet_path}' (FORMAT PARQUET)")
        con.execute(f"COPY {table} TO '{csv_path}' (HEADER, DELIMITER ',')")

        written = con.execute(f"SELECT COUNT(*) FROM read_parquet('{parquet_path}')").fetchone()[0]
        expected = transform_result.row_counts.get(table, 0)
        if written != expected:
            raise ExportIntegrityError(f"Row count mismatch for {table}: wrote {written}, expected {expected}")

        sha = sha256_file(parquet_path)
        export_result.output_files[table] = {
            "parquet": parquet_path,
            "csv": csv_path,
            "row_count": written,
            "sha256": sha,
            "type": "curated",
        }
        export_result.total_rows_exported += written

    # Export YTD revenue tables built by _build_revenue_ytd_tables()
    for table in _YTD_TABLES:
        if table not in transform_result.table_names:
            continue
        parquet_path = str(Path(curated_dir) / f"{table}.parquet")
        csv_path = str(Path(readable_dir) / f"{table}.csv")

        con.execute(f"COPY {table} TO '{parquet_path}' (FORMAT PARQUET)")
        con.execute(f"COPY {table} TO '{csv_path}' (HEADER, DELIMITER ',')")

        written = con.execute(f"SELECT COUNT(*) FROM read_parquet('{parquet_path}')").fetchone()[0]
        sha = sha256_file(parquet_path)
        export_result.output_files[table] = {
            "parquet": parquet_path,
            "csv": csv_path,
            "row_count": written,
            "sha256": sha,
            "type": "ytd",
        }
        export_result.total_rows_exported += written

    # Export cumulative tables (legacy path for any future cumulative_* tables)
    cumulative_tables = [
        name for name in transform_result.table_names if name.startswith("cumulative_")
    ]
    for table in cumulative_tables:
        base_name = table
        parquet_path = str(Path(curated_dir) / f"{base_name}.parquet")
        csv_path = str(Path(readable_dir) / f"{base_name}.csv")

        con.execute(f"COPY {table} TO '{parquet_path}' (FORMAT PARQUET)")
        con.execute(f"COPY {table} TO '{csv_path}' (HEADER, DELIMITER ',')")

        written = con.execute(f"SELECT COUNT(*) FROM read_parquet('{parquet_path}')").fetchone()[0]
        expected = transform_result.row_counts.get(table, 0)
        if written != expected:
            raise ExportIntegrityError(f"Row count mismatch for {table}: wrote {written}, expected {expected}")

        sha = sha256_file(parquet_path)
        export_result.output_files[table] = {
            "parquet": parquet_path,
            "csv": csv_path,
            "row_count": written,
            "sha256": sha,
            "type": "cumulative",
        }
        export_result.total_rows_exported += written

    # Export monthly summary views to CSV
    summaries_dir = str(Path(readable_dir) / "summaries")
    os.makedirs(summaries_dir, exist_ok=True)
    for view in _MONTHLY_SUMMARY_VIEWS:
        if not _view_exists(con, view):
            continue
        csv_path = str(Path(summaries_dir) / f"{view}.csv")
        con.execute(f"COPY {view} TO '{csv_path}' (HEADER, DELIMITER ',')")
        export_result.summary_files[view] = csv_path

    # Export YTD summary views to CSV
    ytd_dir = str(Path(readable_dir) / "ytd_summaries")
    os.makedirs(ytd_dir, exist_ok=True)
    for view in _YTD_SUMMARY_VIEWS:
        if not _view_exists(con, view):
            continue
        csv_path = str(Path(ytd_dir) / f"{view}.csv")
        con.execute(f"COPY {view} TO '{csv_path}' (HEADER, DELIMITER ',')")
        export_result.summary_files[view] = csv_path

    # Print export summary
    print("\n── Export Summary ──")
    for table, info in export_result.output_files.items():
        print(f"  [{info['type']}] {table}: {info['row_count']} rows → {info['parquet']}")
        print(f"           readable  → {info['csv']}")
    for view, csv_path in export_result.summary_files.items():
        print(f"  [summary] {view} → {csv_path}")
    print(f"\n  Total rows exported: {export_result.total_rows_exported}")

    return export_result
