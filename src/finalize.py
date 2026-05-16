from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import duckdb

if __package__ in {None, ""}:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from src.utils import format_table, sha256_file
    from src.reporting_db import build_reporting_db
else:
    from .utils import format_table, sha256_file
    from .reporting_db import build_reporting_db


class FinalizeError(Exception):
    pass


def run_clear_finalize(month: str, config: dict) -> dict:
    """
    Remove finalized data for a month, reverting it to un-finalized state.
    The curated output in data/curated/ is NOT affected.
    """
    paths = config["paths"]
    fin_dir = Path(paths["finalized_month_dir"])

    if not fin_dir.exists():
        raise FinalizeError(
            f"Month {month} is not finalized — no directory found at {fin_dir}."
        )

    # On Unix, unlock read-only permissions set by run_finalize before deletion
    if os.name != "nt":
        for p in sorted(fin_dir.rglob("*"), reverse=True):
            try:
                p.chmod(0o755)
            except OSError:
                pass
        try:
            fin_dir.chmod(0o755)
        except OSError:
            pass

    file_count = sum(1 for p in fin_dir.rglob("*") if p.is_file())
    shutil.rmtree(fin_dir)
    print(f"Cleared finalization for {month}: removed {fin_dir} ({file_count} file(s)).")
    return {"month": month, "cleared_dir": str(fin_dir), "files_removed": file_count}


@dataclass
class FinalizeResult:
    status: str          # 'finalized' | 'cancelled'
    month: str
    source_version: int
    fin_dir: str
    files: dict
    meta_path: str


# Monthly parquet filenames to copy to data/finalized/YYYY/MM/ (never cumulative_* or ytd_*).
# mart_sqldb_original.parquet is the immutable RAW snapshot per month and the
# partition source for curated_revenue_monthly YTD accumulation in subsequent
# monthly runs. We deliberately finalize the *raw* shape (no mis-ship deferrals
# applied) so that ledger edits applied later flow through prior months
# automatically without re-finalization.
_MONTHLY_PARQUETS = [
    "curated_revenue.parquet",
    "mart_sqldb_original.parquet",
    "curated_backlog.parquet",
    "curated_gl.parquet",
]

# Alternate filenames that some pipeline versions may produce.
# Pipelines built before the mis-ship rename produced mart_sqldb.parquet
# (raw shape, same data) — accept it as a source for mart_sqldb_original.parquet.
_PARQUET_ALTERNATES: dict[str, str] = {
    "curated_backlog.parquet": "curated_order_backlog.parquet",
    "mart_sqldb_original.parquet": "mart_sqldb.parquet",
}


def run_finalize(month: str, config: dict, force: bool = False) -> FinalizeResult:
    paths = config["paths"]
    year, month_num = month.split("-")
    curated_root = Path(paths["curated_root"])
    fin_dir = Path(paths["finalized_month_dir"])
    meta_path = fin_dir / "finalized_meta.json"

    # STEP 1: Find latest curated version
    month_curated_dir = curated_root / year / month_num
    latest_version = 0
    source_dir: "Path | None" = None

    if month_curated_dir.exists():
        for vdir in month_curated_dir.iterdir():
            if not vdir.is_dir() or not vdir.name.startswith("v"):
                continue
            try:
                n = int(vdir.name[1:])
            except ValueError:
                continue
            # Check for curated parquets (report_meta.json is written to the output
        # dir, not the curated dir, so it can't be used as the presence indicator)
        if any((vdir / p).is_file() for p in _MONTHLY_PARQUETS) and n > latest_version:
                latest_version = n
                source_dir = vdir

    if source_dir is None:
        raise FinalizeError(
            f"No curated pipeline output found for {month} in {month_curated_dir}.\n"
            "Run the full pipeline first (menu option 2) before finalizing."
        )

    # STEP 2: Check if already finalized
    finalization_history: list[dict] = []
    if meta_path.exists():
        try:
            with meta_path.open("r", encoding="utf-8") as fh:
                existing_meta = json.load(fh)
            finalization_history = existing_meta.get("finalization_history", [])
            prev_at = existing_meta.get("finalized_at", "unknown")
            prev_ver = existing_meta.get("curated_run_version", "?")
            print(f"WARNING: {month} was already finalized at {prev_at} (from v{prev_ver}).")
            print(f"Finalization history: {len(finalization_history)} previous run(s).")
        except (json.JSONDecodeError, OSError):
            pass

        if not force:
            answer = input(
                f"Re-finalize {month}? This will overwrite finalized data. (yes/no): "
            ).strip().lower()
            if answer != "yes":
                return FinalizeResult(
                    status="cancelled",
                    month=month,
                    source_version=latest_version,
                    fin_dir=str(fin_dir),
                    files={},
                    meta_path=str(meta_path),
                )

    # STEP 3 & 4: Copy monthly parquets only (never cumulative_*)
    os.makedirs(fin_dir, exist_ok=True)

    # Temporarily unlock fin_dir if previously chmod'd read-only
    if os.name != "nt":
        try:
            fin_dir.chmod(0o755)
            for child in fin_dir.iterdir():
                try:
                    child.chmod(0o644)
                except OSError:
                    pass
        except OSError:
            pass

    files_meta: dict[str, dict] = {}
    con = duckdb.connect()
    try:
        # Build the list of (src_path, target_filename) pairs to copy.
        # item_cost.parquet lives in data/prepared/, not in source_dir, so it
        # needs special handling — without this, reporting.db all_item_cost
        # stays empty even after finalize.
        prepared_dir = Path("data") / "prepared" / year / month_num
        copy_jobs: list[tuple[Path, str]] = []
        for canonical in _MONTHLY_PARQUETS:
            src_path = source_dir / canonical
            target_filename = canonical
            if not src_path.is_file():
                alt = _PARQUET_ALTERNATES.get(canonical)
                if alt:
                    alt_path = source_dir / alt
                    if alt_path.is_file():
                        src_path = alt_path
                        target_filename = alt
            if src_path.is_file():
                copy_jobs.append((src_path, target_filename))

        ic_src = prepared_dir / "item_cost.parquet"
        if ic_src.is_file():
            ic_rows = con.execute(
                f"SELECT COUNT(*) FROM read_parquet('{ic_src.as_posix()}')"
            ).fetchone()[0]
            if ic_rows > 0:
                copy_jobs.append((ic_src, "item_cost.parquet"))

        for src_path, target_filename in copy_jobs:
            dst_path = fin_dir / target_filename
            shutil.copy2(src_path, dst_path)

            src_sha = sha256_file(str(src_path))
            dst_sha = sha256_file(str(dst_path))
            if dst_sha != src_sha:
                raise FinalizeError(
                    f"Integrity check failed after copying {target_filename}: SHA256 mismatch."
                )

            row_count = con.execute(
                f"SELECT COUNT(*) FROM read_parquet('{dst_path}')"
            ).fetchone()[0]

            files_meta[target_filename] = {
                "sha256": dst_sha,
                "rows": int(row_count),
                "size_bytes": dst_path.stat().st_size,
            }

        # STEP 5: Control totals
        def _sum_col(parquet_name: str, col: str) -> float:
            p = fin_dir / parquet_name
            if not p.is_file():
                return 0.0
            val = con.execute(
                f"SELECT COALESCE(SUM({col}), 0) FROM read_parquet('{p}')"
            ).fetchone()[0]
            return float(val or 0)

        # mart_sqldb_original.parquet holds the RAW per-month snapshot (no mis-ship
        # deferrals applied) so totals here reconcile directly against QAD source data.
        # The deferred view (mart_sqldb) is rebuilt at every run from this parquet
        # plus the current ledger.
        control_totals = {
            "total_revenue": _sum_col("mart_sqldb_original.parquet", "ext_inv_val"),
            "total_consol_sm": _sum_col("mart_sqldb_original.parquet", "consol_sm_usd"),
            "total_gl_debits": _sum_col("curated_gl.parquet", "debit"),
            "total_gl_credits": _sum_col("curated_gl.parquet", "credit"),
        }
    finally:
        con.close()

    # STEP 5: Write finalized_meta.json
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    finalization_history.append({
        "finalized_at": now,
        "curated_run_version": latest_version,
        "finalized_from": str(source_dir),
    })
    meta = {
        "month": month,
        "finalized_at": now,
        "finalized_from": str(source_dir),
        "curated_run_version": latest_version,
        "files": files_meta,
        "control_totals": control_totals,
        "finalization_history": finalization_history,
    }
    with meta_path.open("w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=2)
        fh.write("\n")

    # STEP 6: chmod 0o555 recursively (Unix only)
    if os.name != "nt":
        paths_to_lock = [fin_dir] + sorted(fin_dir.rglob("*"))
        for p in paths_to_lock:
            try:
                p.chmod(0o555)
            except OSError as exc:
                print(f"Warning: could not set read-only permissions on {p}: {exc}")

    # STEP 7: Print summary
    summary_rows = [
        [fname, str(fmeta["rows"]), str(fmeta["size_bytes"]), fmeta["sha256"][:12]]
        for fname, fmeta in files_meta.items()
    ]
    print(format_table(["File", "Rows", "Bytes", "SHA256"], summary_rows))
    print(f"Finalized {month} (from v{latest_version}) -> {fin_dir}")

    build_reporting_db(config)

    return FinalizeResult(
        status="finalized",
        month=month,
        source_version=latest_version,
        fin_dir=str(fin_dir),
        files=files_meta,
        meta_path=str(meta_path),
    )
