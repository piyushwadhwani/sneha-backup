"""Item Group Pipeline
-------------------
Reads HSIOCFC_REVENUE and HSIOCHN_REVENUE from the raw_temp folder for a given
month, looks up ItemGroupMapping (snapshot first, then current), replaces the
PG and Item Group columns with the mapped values, and prints a quality-check
summary showing how many rows have a NULL Item Group (i.e. PC not found in the
mapping).

Usage:
    python src/item_group_pipeline.py --month 2026-04
    python src/item_group_pipeline.py --month 2026-04 --raw-temp-dir data/raw_temp
    python src/item_group_pipeline.py --month 2026-04 --sheet Sheet1
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import duckdb

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MONTH_RE = re.compile(r"^\d{4}-\d{2}$")

REVENUE_FILES = [
    "HSIOCFC_REVENUE.xlsx",
    "HSIOCHN_REVENUE.xlsx",
]

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _sql_literal(value: str) -> str:
    """Safely quote a string value for use in DuckDB SQL."""
    escaped = value.replace("'", "''")
    return f"'{escaped}'"


def _raw_temp_path(month: str, raw_temp_dir: str) -> Path:
    year, month_num = month.split("-")
    return Path(raw_temp_dir) / year / month_num


def _resolve_item_group_mapping(month: str) -> Path:
    """Return the ItemGroupMapping path for the given month.

    Checks the month snapshot folder first; falls back to mappings/current.
    """
    year, month_num = month.split("-")
    snapshot_path = (
        Path("mappings") / "snapshots" / year / month_num / "ItemGroupMapping.xlsx"
    )
    if snapshot_path.exists():
        return snapshot_path

    current_path = Path("mappings") / "current" / "ItemGroupMapping.xlsx"
    if current_path.exists():
        return current_path

    raise FileNotFoundError(
        f"ItemGroupMapping not found.\n"
        f"  Snapshot checked : {snapshot_path}\n"
        f"  Current checked  : {current_path}"
    )


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------


def run_pipeline(
    month: str,
    raw_temp_dir: str = "data/raw_temp",
    sheet: str = "Sheet1",
) -> None:
    if not MONTH_RE.fullmatch(month):
        raise ValueError(f"Month must be in YYYY-MM format, got: {month!r}")

    folder = _raw_temp_path(month, raw_temp_dir)
    if not folder.exists():
        raise FileNotFoundError(f"Raw temp folder not found: {folder}")

    mapping_path = _resolve_item_group_mapping(month)

    print(f"Month           : {month}")
    print(f"Raw temp folder : {folder}")
    print(f"ItemGroupMapping: {mapping_path}")
    print(f"Sheet           : {sheet}")
    print()

    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial;")

    # ------------------------------------------------------------------
    # Load ItemGroupMapping
    # ------------------------------------------------------------------
    con.execute(
        f"""
        CREATE TABLE item_group_mapping AS
        SELECT DISTINCT
            NULLIF(TRIM(CAST("PC" AS VARCHAR)), '')        AS pc,
            NULLIF(TRIM(CAST("PG" AS VARCHAR)), '')        AS pg_mapped,
            NULLIF(TRIM(CAST("ItemGroup" AS VARCHAR)), '')  AS item_group_mapped
        FROM read_xlsx({_sql_literal(str(mapping_path))}, header=True, sheet={_sql_literal(sheet)}, all_varchar=True)
        WHERE NULLIF(TRIM(CAST("PC" AS VARCHAR)), '') IS NOT NULL
        """
    )

    mapping_row_count = con.execute(
        "SELECT COUNT(*) FROM item_group_mapping"
    ).fetchone()[0]
    print(f"ItemGroupMapping loaded: {mapping_row_count:,} distinct PC entries")
    print()

    # ------------------------------------------------------------------
    # Process each revenue file
    # ------------------------------------------------------------------
    results: dict[str, dict] = {}

    for filename in REVENUE_FILES:
        source_path = folder / filename
        if not source_path.exists():
            print(f"  SKIP: {filename} not found in {folder}")
            continue

        name = Path(filename).stem  # e.g. HSIOCFC_REVENUE

        # Load raw file
        con.execute(
            f"""
            CREATE TABLE raw_{name} AS
            SELECT * FROM read_xlsx({_sql_literal(str(source_path))}, header=True, sheet={_sql_literal(sheet)}, all_varchar=True)
            """
        )

        total_rows = con.execute(f'SELECT COUNT(*) FROM raw_{name}').fetchone()[0]

        # Enrich: LEFT JOIN on PC to replace PG and Item Group
        con.execute(
            f"""
            CREATE TABLE enriched_{name} AS
            SELECT
                r.*,
                m.pg_mapped          AS mapped_PG,
                m.item_group_mapped  AS mapped_Item_Group
            FROM raw_{name} r
            LEFT JOIN item_group_mapping m
                ON NULLIF(TRIM(CAST(r."PC" AS VARCHAR)), '') = m.pc
            """
        )

        # QC counts
        null_item_group = con.execute(
            f'SELECT COUNT(*) FROM enriched_{name} WHERE mapped_Item_Group IS NULL'
        ).fetchone()[0]

        null_pc_count = con.execute(
            f"""
            SELECT COUNT(*) FROM enriched_{name}
            WHERE NULLIF(TRIM(CAST("PC" AS VARCHAR)), '') IS NULL
            """
        ).fetchone()[0]

        # Top unmatched PC values (excludes blank/null PC rows)
        unmapped_pc_rows = con.execute(
            f"""
            SELECT
                NULLIF(TRIM(CAST("PC" AS VARCHAR)), '') AS pc_value,
                COUNT(*) AS row_count
            FROM enriched_{name}
            WHERE mapped_Item_Group IS NULL
              AND NULLIF(TRIM(CAST("PC" AS VARCHAR)), '') IS NOT NULL
            GROUP BY pc_value
            ORDER BY row_count DESC
            LIMIT 20
            """
        ).fetchall()

        results[filename] = {
            "total_rows": total_rows,
            "null_item_group": null_item_group,
            "null_pc": null_pc_count,
            "unmapped_pc": unmapped_pc_rows,
        }

    con.close()

    # ------------------------------------------------------------------
    # Quality Check Summary
    # ------------------------------------------------------------------
    if not results:
        print("No revenue files were processed.")
        return

    print("=" * 62)
    print("  QUALITY CHECK SUMMARY — Item Group Mapping")
    print("=" * 62)

    grand_total = 0
    grand_null = 0

    for filename, stats in results.items():
        total = stats["total_rows"]
        null_ig = stats["null_item_group"]
        null_pc = stats["null_pc"]
        matched = total - null_ig
        pct_null = (null_ig / total * 100) if total > 0 else 0.0

        print(f"\n  File  : {filename}")
        print(f"  {'Total rows':<28}: {total:>8,}")
        print(f"  {'Mapped (Item Group set)':<28}: {matched:>8,}")
        print(f"  {'Item Group NULL (no match)':<28}: {null_ig:>8,}  ({pct_null:.1f}%)")
        if null_pc > 0:
            print(f"  {'  of which blank/null PC':<28}: {null_pc:>8,}")

        if stats["unmapped_pc"]:
            print(f"\n  PC values not found in ItemGroupMapping:")
            print(f"  {'PC Value':<24} {'Rows':>8}")
            print(f"  {'-' * 24} {'-' * 8}")
            for pc_val, count in stats["unmapped_pc"]:
                print(f"  {str(pc_val):<24} {count:>8,}")

        grand_total += total
        grand_null += null_ig

    if len(results) > 1:
        grand_matched = grand_total - grand_null
        grand_pct = (grand_null / grand_total * 100) if grand_total > 0 else 0.0
        print(f"\n{'─' * 62}")
        print(f"  COMBINED TOTAL")
        print(f"  {'Total rows':<28}: {grand_total:>8,}")
        print(f"  {'Mapped (Item Group set)':<28}: {grand_matched:>8,}")
        print(f"  {'Item Group NULL (no match)':<28}: {grand_null:>8,}  ({grand_pct:.1f}%)")

    print()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Apply ItemGroupMapping to HSIOCFC_REVENUE and HSIOCHN_REVENUE "
            "and print quality-check stats for unmatched Item Groups."
        )
    )
    parser.add_argument(
        "--month",
        required=True,
        metavar="YYYY-MM",
        help="Reporting month, e.g. 2026-04",
    )
    parser.add_argument(
        "--raw-temp-dir",
        default="data/raw_temp",
        metavar="DIR",
        help="Root raw_temp directory (default: data/raw_temp)",
    )
    parser.add_argument(
        "--sheet",
        default="Sheet1",
        metavar="SHEET",
        help="Excel sheet name to read from source files (default: Sheet1)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    try:
        run_pipeline(
            month=args.month,
            raw_temp_dir=args.raw_temp_dir,
            sheet=args.sheet,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
