"""
generate_curated_revenue.py
---------------------------
Exports curated revenue for the report month to Excel using Polars + xlsxwriter.

Data source: data/reporting/reporting.db — curated_revenue_ytd view (built by
run_finalize → build_reporting_db). The DB must exist before calling this.
Column names follow mart_sqldb snake_case convention.

Public API
----------
generate_curated_revenue(month, config, reporting_db_path=None) -> str
    Reads the current month from curated_revenue_ytd, writes a formatted
    Excel workbook, returns the output path.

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

import duckdb

logger = logging.getLogger(__name__)

_SHEET = "Curated Revenue"

_FMT_CURRENCY = "#,##0.00"
_FMT_INTEGER  = "#,##0"
_FMT_DATE     = "yyyy-mm-dd"

# mart_sqldb snake_case column names (as stored in all_revenue / curated_revenue_ytd)
_CURRENCY_COLS = {
    "ext_inv_val", "consol_sm_usd", "dm_usd", "dl", "burden", "landing",
    "consol_cost", "calc_consol_cost", "calc_sm", "diff_cost", "tor_total",
    "ext_gm", "ext_inv_val_original_currency", "price_original_currency",
    "std_cost_original_currency", "ext_gm_original_currency", "cost", "so_price",
}

_INTEGER_COLS = {"qty_invoiced", "inv_yyyymm", "ord_yyyymm"}

_DATE_COLS = {"inv_date", "ord_date", "date_booked"}

_COL_WIDTHS: dict[str, int] = {
    "inv_yyyymm":    10,
    "inv_date":      13,
    "ord_yyyymm":    10,
    "ord_date":      13,
    "end_cust":      30,
    "bill_to":        9,
    "name":          30,
    "cust_type":     12,
    "item_group":    12,
    "item_number":   18,
    "pn_nohyphen":   16,
    "description":   28,
    "site":           8,
    "domain":        10,
    "ext_inv_val":   15,
    "consol_sm_usd": 14,
    "dm_usd":        14,
    "tor_total":     14,
    "date_booked":   13,
}


# ── helpers ───────────────────────────────────────────────────────────────────

def _open_reporting_db(reporting_db_path: str) -> duckdb.DuckDBPyConnection:
    db = Path(reporting_db_path)
    if not db.exists():
        raise FileNotFoundError(
            f"reporting.db not found: {db}\n"
            "Run run_finalize() to build it."
        )
    return duckdb.connect(str(db), read_only=True)


def _read_curated_revenue(con: duckdb.DuckDBPyConnection, yyyymm_str: str):
    """Read curated_revenue_ytd for the report month and return a Polars DataFrame."""
    import polars as pl

    result = con.execute(
        """
        SELECT *
        FROM curated_revenue_ytd
        WHERE finalized_yyyymm = ?
        ORDER BY end_cust, inv_date, invoice_number
        """,
        [yyyymm_str],
    )
    cols = [d[0] for d in result.description]
    rows = result.fetchall()
    return pl.DataFrame(
        {col: [r[i] for r in rows] for i, col in enumerate(cols)},
        infer_schema_length=1000,
    )


def _build_column_formats(columns: list[str]) -> dict[str, str]:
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
    reporting_db_path=None,
) -> str:
    """
    Export curated_revenue for *month* to an Excel workbook.

    Parameters
    ----------
    month             : YYYY-MM reporting month, e.g. "2026-04"
    config            : pipeline config dict from load_settings() / PipelineConfig.to_dict()
    reporting_db_path : path to reporting.db; defaults to config["paths"]["reporting_db"]
                        or "data/reporting/reporting.db"

    Returns
    -------
    Path to the generated workbook as a string.
    """
    year, month_num = month.split("-")
    yyyymm_str = year + month_num  # "202604" — matches finalized_yyyymm VARCHAR

    output_dir = Path(config.get("paths", {}).get(
        "output_version_dir", f"output/{year}/{month_num}/v1"
    ))
    output_dir.mkdir(parents=True, exist_ok=True)
    run_version = config.get("run_version", 1)
    wb_filename = f"curated_revenue_{year}_{month_num}_v{run_version}.xlsx"
    wb_path = output_dir / wb_filename

    print(f"  [curated_revenue] Month: {month}  output: {wb_path}")
    logger.info("generate_curated_revenue: month=%s output=%s", month, wb_path)

    if reporting_db_path is None:
        reporting_db_path = config.get("paths", {}).get(
            "reporting_db", "data/reporting/reporting.db"
        )

    con = _open_reporting_db(str(reporting_db_path))
    try:
        print("  [curated_revenue] Reading curated_revenue_ytd...")
        df = _read_curated_revenue(con, yyyymm_str)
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
        con.close()

    return str(wb_path)


# ── standalone config ─────────────────────────────────────────────────────────

def _standalone_config(month: str) -> dict:
    year, month_num = month.split("-")
    return {
        "month":       month,
        "run_version": 1,
        "paths": {
            "output_version_dir": f"output/{year}/{month_num}/v1",
            "reporting_db":       "data/reporting/reporting.db",
        },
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
