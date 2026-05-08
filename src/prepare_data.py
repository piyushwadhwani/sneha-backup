"""
Polars-based file preparation layer.

Purpose
-------
Convert raw Excel/CSV source files (raw_temp or raw) and mapping snapshot
files into normalised Parquet files in data/prepared/YYYY/MM/.  The SQLMesh
staging models read from these Parquet files instead of directly from Excel,
which removes the need for the DuckDB `excel` extension and makes column-name
sanitisation a Python concern rather than a SQL concern.

Polars handles:
  - Reading Excel/CSV with encoding resilience
  - Lower-casing and sanitising column names (spaces → underscores, etc.)
  - Trimming leading/trailing whitespace from string columns
  - Writing deterministic Parquet output

Polars does NOT handle:
  - Business joins or enrichment (that is SQLMesh's job)
  - Type coercion beyond what is safe for storage
  - Any transformation that belongs in the SQL layer

Usage
-----
Called automatically by run_sqlmesh.py before the SQLMesh plan runs.
Can also be invoked standalone for debugging:

    python src/prepare_data.py --month 2026-05

Required config keys (from load_settings()):
    paths.raw_revenue_path
    paths.raw_backlog_path
    paths.raw_gl_path
    paths.snapshot_dir
    paths.mappings_current         (optional fallback for missing snapshots)
    transform.excel_data_sheet     (default: Sheet1)

Output
------
    data/prepared/YYYY/MM/
        revenue.parquet
        backlog.parquet
        gl_transactions.parquet
        customer_mapping.parquet
        account_mapping.parquet
        item_mapping.parquet
        site_mapping.parquet
        item_group_mapping.parquet   (if file exists)
        hsiocfc_revenue.parquet      (if file exists)
        hsiochn_revenue.parquet      (if file exists)
"""
from __future__ import annotations

import logging
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

# ---------------------------------------------------------------------------
# Path bootstrap (supports both direct execution and package import)
# ---------------------------------------------------------------------------
if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from src.config_loader import load_settings
else:
    from .config_loader import load_settings

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Column-name sanitiser (mirrors _sanitize_column_name in transform.py)
# ---------------------------------------------------------------------------

def _sanitize_col(name: str) -> str:
    """Convert raw Excel header to a safe snake_case identifier."""
    s = re.sub(r"[^A-Za-z0-9]+", "_", str(name).strip().lower())
    s = re.sub(r"_+", "_", s).strip("_")
    if not s:
        s = "col"
    if s[0].isdigit():
        s = f"col_{s}"
    return s


# ---------------------------------------------------------------------------
# Result dataclass
# ---------------------------------------------------------------------------

@dataclass
class PrepareResult:
    prepared_dir: str
    files_written: dict[str, str] = field(default_factory=dict)   # logical_name -> path
    files_skipped: dict[str, str] = field(default_factory=dict)   # logical_name -> reason
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Core helpers
# ---------------------------------------------------------------------------

def _import_polars():
    """Import polars, raising a clear error if not installed."""
    try:
        import polars as pl
        return pl
    except ImportError:
        raise ImportError(
            "Polars is required for the data preparation step.\n"
            "Install it with:  pip install polars>=0.20.0\n"
            "Or run:           pip install -r requirements.txt"
        )


def _read_excel(pl, path: Path, sheet: str) -> Any:
    """
    Read an Excel file into a Polars DataFrame.
    Falls back to reading sheet index 0 if the named sheet fails.
    Raises FileNotFoundError if the file does not exist.
    """
    if not path.exists():
        raise FileNotFoundError(
            f"Required source file not found: {path}\n"
            f"Run 'promote' to copy files from raw_temp, or check the configured paths."
        )
    try:
        df = pl.read_excel(path, sheet_name=sheet)
    except Exception:
        # Some files use numeric sheet index or only have one sheet
        df = pl.read_excel(path, sheet_id=0)
    return df


def _normalise_columns(pl, df: Any) -> Any:
    """
    Rename all columns to sanitised snake_case.
    Trim string columns.
    """
    rename_map = {}
    used: dict[str, int] = {}
    for col in df.columns:
        base = _sanitize_col(col)
        count = used.get(base, 0)
        alias = base if count == 0 else f"{base}_{count + 1}"
        used[base] = count + 1
        rename_map[col] = alias

    df = df.rename(rename_map)

    # Trim whitespace in string columns
    str_cols = [c for c in df.columns if df[c].dtype == pl.Utf8]
    for c in str_cols:
        df = df.with_columns(pl.col(c).str.strip_chars())

    return df


def _write_parquet(df: Any, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(str(out_path))


def _prepare_one(
    pl,
    label: str,
    source_path: Path,
    out_path: Path,
    sheet: str,
    result: PrepareResult,
    required: bool = True,
) -> Optional[Any]:
    """
    Read one Excel file, normalise columns, write parquet.
    Returns the DataFrame on success, None if the file was skipped.
    """
    if not source_path.exists():
        if required:
            raise FileNotFoundError(
                f"Required file missing: {source_path}\n"
                f"Ensure it has been promoted from raw_temp before running the pipeline."
            )
        else:
            result.files_skipped[label] = f"not found: {source_path}"
            logger.info("Skipping optional file: %s (not found)", source_path)
            return None

    logger.info("Preparing %-35s  →  %s", str(source_path), str(out_path))
    df = _read_excel(pl, source_path, sheet)
    df = _normalise_columns(pl, df)
    _write_parquet(df, out_path)
    result.files_written[label] = str(out_path)
    logger.info("  Written %d rows, %d columns", len(df), len(df.columns))
    return df


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def prepare(month: str, config: dict) -> PrepareResult:
    """
    Convert all source Excel/CSV files for *month* into normalised Parquet.

    Parameters
    ----------
    month  : YYYY-MM reporting month string
    config : pipeline config dict from load_settings()

    Returns
    -------
    PrepareResult  with files_written, files_skipped, and warnings
    """
    pl = _import_polars()

    year, month_num = month.split("-")
    paths = config["paths"]
    transform_cfg = config.get("transform", {})
    sheet = str(transform_cfg.get("excel_data_sheet", "Sheet1"))

    # Output directory
    prepared_dir = Path("data") / "prepared" / year / month_num
    prepared_dir.mkdir(parents=True, exist_ok=True)

    result = PrepareResult(prepared_dir=str(prepared_dir))

    # ------------------------------------------------------------------
    # 1. Raw source files (revenue, backlog, GL)
    # ------------------------------------------------------------------
    _prepare_one(
        pl, "revenue",
        Path(paths["raw_revenue_path"]),
        prepared_dir / "revenue.parquet",
        sheet, result, required=True,
    )
    _prepare_one(
        pl, "backlog",
        Path(paths["raw_backlog_path"]),
        prepared_dir / "backlog.parquet",
        sheet, result, required=True,
    )
    _prepare_one(
        pl, "gl_transactions",
        Path(paths["raw_gl_path"]),
        prepared_dir / "gl_transactions.parquet",
        sheet, result, required=True,
    )

    # ------------------------------------------------------------------
    # 2. Mapping snapshot files
    # ------------------------------------------------------------------
    snap_dir = Path(paths["snapshot_dir"])
    mappings_current = Path(paths.get("mappings_current", "mappings/current"))

    def _snap_path(filename: str) -> Path:
        """Return snapshot path, falling back to current mappings if absent."""
        p = snap_dir / filename
        if not p.exists():
            fallback = mappings_current / filename
            if fallback.exists():
                result.warnings.append(
                    f"Mapping snapshot not found for {filename}; using current mapping as fallback. "
                    "Run 'snapshot' before 'transform' to capture a proper month snapshot."
                )
                return fallback
        return p

    for mapping_key, filename in [
        ("customer_mapping", "customer_mapping.xlsx"),
        ("account_mapping",  "account_mapping.xlsx"),
        ("item_mapping",     "item_mapping.xlsx"),
        ("site_mapping",     "site_mapping.xlsx"),
    ]:
        # Treat as optional if the file doesn't exist — allows running the
        # pipeline during development when not all mappings are ready yet.
        src_path = _snap_path(filename)
        is_present = src_path.exists()
        _prepare_one(
            pl, mapping_key,
            src_path,
            prepared_dir / f"{mapping_key}.parquet",
            sheet, result, required=is_present,
        )

    # ItemGroupMapping is optional
    _prepare_one(
        pl, "item_group_mapping",
        _snap_path("ItemGroupMapping.xlsx"),
        prepared_dir / "item_group_mapping.parquet",
        sheet, result, required=False,
    )

    # ------------------------------------------------------------------
    # 3. Optional HSIOCFC / HSIOCHN revenue files
    #    Paths are resolved from file_locations in config, falling back to
    #    raw_temp if not explicitly configured.
    # ------------------------------------------------------------------
    file_locs = config.get("file_locations", {})
    raw_temp_root = Path(file_locs.get("raw_temp_folder", "data/raw_temp"))
    raw_root = Path(paths.get("raw_month_dir", f"data/raw/{year}/{month_num}"))

    def _hsio_path(default_stem: str) -> Path:
        """Look for an HSIO file in raw/ then raw_temp/."""
        for d in [raw_root, raw_temp_root / year / month_num]:
            for stem in [default_stem.upper(), default_stem.lower(), default_stem]:
                for ext in [".xlsx", ".csv"]:
                    p = d / f"{stem}{ext}"
                    if p.exists():
                        return p
        return raw_root / f"{default_stem}.xlsx"  # will trigger "not found" skipping

    _prepare_one(
        pl, "hsiocfc_revenue",
        _hsio_path("HSIOCFC_REVENUE"),
        prepared_dir / "hsiocfc_revenue.parquet",
        sheet, result, required=False,
    )
    _prepare_one(
        pl, "hsiochn_revenue",
        _hsio_path("HSIOCHN_REVENUE"),
        prepared_dir / "hsiochn_revenue.parquet",
        sheet, result, required=False,
    )

    # ------------------------------------------------------------------
    # Summary
    # ------------------------------------------------------------------
    logger.info(
        "Preparation complete: %d files written, %d skipped, %d warnings",
        len(result.files_written),
        len(result.files_skipped),
        len(result.warnings),
    )
    for label, path in result.files_written.items():
        logger.info("  [OK]      %-30s  %s", label, path)
    for label, reason in result.files_skipped.items():
        logger.info("  [SKIPPED] %-30s  %s", label, reason)
    for w in result.warnings:
        logger.warning("  [WARN]    %s", w)

    return result


# ---------------------------------------------------------------------------
# Standalone CLI for debugging
# ---------------------------------------------------------------------------

def main() -> None:
    import argparse
    from colorama import Fore, Style, init as colorama_init
    colorama_init(autoreset=True)

    parser = argparse.ArgumentParser(
        description="Prepare raw Excel source files → normalised Parquet for SQLMesh"
    )
    parser.add_argument("--month", required=False, help="YYYY-MM reporting month (default: from settings.xlsx)")
    parser.add_argument(
        "--config",
        default="config/settings.xlsx",
        help="Path to settings.xlsx (default: config/settings.xlsx)",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s  %(levelname)-8s  %(message)s",
        datefmt="%H:%M:%S",
    )

    config = load_settings(args.config)
    month = args.month or str(config.get("month", ""))
    if not month:
        print(Fore.RED + "ERROR: report month not set. Use --month YYYY-MM or set it in settings.xlsx.")
        sys.exit(1)

    print(Fore.CYAN + f"Preparing data for {month}...")
    result = prepare(month, config)

    print(Fore.GREEN + Style.BRIGHT + f"\n✓ {len(result.files_written)} files prepared in {result.prepared_dir}")
    for label, path in result.files_written.items():
        print(f"  {label:<35}  {path}")
    if result.files_skipped:
        print(Fore.YELLOW + f"\n  {len(result.files_skipped)} optional files skipped:")
        for label, reason in result.files_skipped.items():
            print(Fore.YELLOW + f"  {label:<35}  {reason}")
    if result.warnings:
        print(Fore.YELLOW + f"\n  {len(result.warnings)} warnings:")
        for w in result.warnings:
            print(Fore.YELLOW + f"  * {w}")


if __name__ == "__main__":
    main()
