"""
generate_curated_revenue.py
---------------------------
Exports reporting_automation.curated_revenue to Excel using Polars + xlsxwriter.

The DuckDB must already have curated_revenue materialized (SQLMesh plan applied).

Public API
----------
generate_curated_revenue(month, config, con=None) -> str
    Reads curated_revenue, writes a formatted Excel workbook, returns output path.

Output (example 2026-04, v1)
-----------------------------
  output/2026/04/v1/curated_revenue_2026_04_v1.xlsx

Standalone usage
----------------
  python src/reports/generate_curated_revenue.py --month 2026-04
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import duckdb as _duckdb

logger = logging.getLogger(__name__)

_SM_SCHEMA = "reporting_automation"
_SHEET     = "Curated Revenue"

# xlsxwriter format strings
_FMT_CURRENCY = "#,##0.00"
_FMT_INTEGER  = "#,##0"
_FMT_DATE     = "yyyy-mm-dd"
_FMT_PCT      = "0.00%"

# Columns that get currency format
_CURRENCY_COLS = {
    "Ext Inv Val", "Consol SM$", "DM$", "DL", "Burden", "Landing",
    "Consol. Cost", "Calc Consol Cost", "Calc SM", "Diff Cost", "TOR Total",
    "EXT GM", "Ext Inv Val(OriginalCurrency)", "Price(OriginalCurrency)",
    "Std Cost(OriginalCurrency)", "EXT GM(OriginalCurrency)", "Cost", "SO Price",
}

# Columns that get integer format
_INTEGER_COLS = {"Qty Invoiced", "INV_YYYYMM", "ORD_YYYYMM"}

# Columns that get date format
_DATE_COLS = {"Inv Date", "Ord Date", "Date Booked"}

# Approximate column widths (characters); unspecified columns default to 14
_COL_WIDTHS: dict[str, int] = {
    "INV_YYYYMM":               10,
    "Inv Date":                 13,
    "ORD_YYYYMM":               10,
    "Ord Date":                 13,
    "EndCust":                  30,
    "Bill To":                   9,
    "Name":                     30,
    "Cust Type":                12,
    "Item Group":               12,
    "Item Number":              18,
    "PN_NoHyphen":              16,
    "Description":              28,
    "Site":                      8,
    "Domain":                   10,
    "Ext Inv Val":              15,
    "Consol SM$":               14,
    "DM$":                      14,
    "TOR Total":                14,
    "Date Booked":              13,
}


# ── helpers ───────────────────────────────────────────────────────────────────

def _open_duckdb(month: str):
    import duckdb
    year, month_num = month.split("-")
    db_path = Path("data") / "transform" / year / month_num / "sqlmesh.db"
    if not db_path.exists():
        raise FileNotFoundError(
            f"DuckDB not found: {db_path}\n"
            f"Run the SQLMesh pipeline for {month} first."
        )
    return duckdb.connect(str(db_path), read_only=True), True


def _read_curated_revenue(con, yyyymm: int):
    """Read curated_revenue for the report month and return a Polars DataFrame."""
    import polars as pl

    result = con.execute(
        f"""
        SELECT *
        FROM {_SM_SCHEMA}.curated_revenue
        WHERE "INV_YYYYMM" = ?
        ORDER BY "EndCust", "Inv Date", "Invoice Number"
        """,
        [yyyymm],
    )
    cols = [d[0] for d in result.description]
    rows = result.fetchall()
    return pl.DataFrame(
        {col: [r[i] for r in rows] for i, col in enumerate(cols)},
        infer_schema_length=1000,
    )


def _build_column_formats(columns: list[str]) -> dict[str, str]:
    """Map column names to xlsxwriter format strings for polars write_excel."""
    fmt: dict[str, str] = {}
    for col in columns:
        if col in _CURRENCY_COLS:
            fmt[col] = _FMT_CURRENCY
        elif col in _INTEGER_COLS:
            fmt[col] = _FMT_INTEGER
        elif col in _DATE_COLS:
            fmt[col] = _FMT_DATE
    return fmt


def _build_column_widths(columns: list[str]) -> dict[str, int]:
    return {col: _COL_WIDTHS.get(col, 14) for col in columns}


# ── main entry point ──────────────────────────────────────────────────────────

def generate_curated_revenue(
    month: str,
    config: dict,
    con=None,
) -> str:
    """
    Export curated_revenue for *month* to an Excel workbook.

    Parameters
    ----------
    month  : YYYY-MM reporting month, e.g. "2026-04"
    config : pipeline config dict from load_settings() / PipelineConfig.to_dict()
    con    : open DuckDB connection. If None, one is opened from the DB path.

    Returns
    -------
    Path to the generated workbook as a string.
    """
    year, month_num = month.split("-")
    yyyymm = int(year) * 100 + int(month_num)

    output_dir = Path(config.get("paths", {}).get(
        "output_version_dir", f"output/{year}/{month_num}/v1"
    ))
    output_dir.mkdir(parents=True, exist_ok=True)
    run_version = config.get("run_version", 1)
    wb_filename = f"curated_revenue_{year}_{month_num}_v{run_version}.xlsx"
    wb_path = output_dir / wb_filename

    print(f"  [curated_revenue] Month: {month}  output: {wb_path}")
    logger.info("generate_curated_revenue: month=%s output=%s", month, wb_path)

    _own_con = False
    if con is None:
        con, _own_con = _open_duckdb(month)

    try:
        print("  [curated_revenue] Reading curated_revenue...")
        df = _read_curated_revenue(con, yyyymm)
        print(f"  [curated_revenue] Rows: {len(df):,}  Columns: {len(df.columns)}")

        if df.is_empty():
            logger.warning("generate_curated_revenue: no rows for %s", month)

        col_formats = _build_column_formats(df.columns)
        col_widths  = _build_column_widths(df.columns)

        print("  [curated_revenue] Writing Excel...")
        df.write_excel(
            workbook=str(wb_path),
            worksheet=_SHEET,
            table_style="TableStyleMedium2",
            column_formats=col_formats,
            column_widths=col_widths,
            autofit=False,
            freeze_panes=(1, 0),
            header_format={"bold": True, "bg_color": "#D9E1F2", "border": 1},
        )

        print(f"  [curated_revenue] Saved: {wb_path}")
        logger.info(
            "generate_curated_revenue: saved %s (%d rows, %d cols)",
            wb_path, len(df), len(df.columns),
        )

    finally:
        if _own_con:
            con.close()

    return str(wb_path)


# ── standalone config ─────────────────────────────────────────────────────────

def _standalone_config(month: str) -> dict:
    year, month_num = month.split("-")
    return {
        "month":       month,
        "run_version": 1,
        "paths": {"output_version_dir": f"output/{year}/{month_num}/v1"},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Export curated_revenue to Excel for a given report month."
    )
    parser.add_argument("--month",  default="2026-04", help="Report month YYYY-MM")
    parser.add_argument("--config", default=None,      help="Path to settings.yaml (optional)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")

    if args.config:
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
            from src.config import load_config_from_yaml
            cfg = load_config_from_yaml(args.config).to_dict()
        except Exception as exc:
            print(f"Could not load config: {exc}", file=sys.stderr)
            return 1
    else:
        cfg = _standalone_config(args.month)

    try:
        out = generate_curated_revenue(args.month, cfg)
    except (FileNotFoundError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(f"Done. Workbook: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
