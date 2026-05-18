"""
Excel rendering for the report framework.

The single public function is :func:`write_xlsx`: it takes a polars DataFrame
plus an :class:`ExcelSchema` and returns xlsx bytes.

Renderer features:
  * Column widths and number formats from ``ExcelCol``.
  * Frozen header (default ``A2``), optional autofilter.
  * Bold header row with neutral fill.
  * Optional conditional formatting (color scale) per column.
  * ``show_if(params)`` filtering for parameterised column lists.
  * Multi-sheet support via ``ExcelSchema.sheets``.
  * Auto-schema fallback when no schema is declared — column names become
    snake-case-titled labels and numeric currency-ish columns get an
    accounting format.

Performance: small reports (a few thousand rows) render in <1 s.  We use
openpyxl directly (no pandas dependency for the writer) so we keep memory
flat over polars DataFrames.
"""
from __future__ import annotations

import io
import re
from datetime import datetime, time
from typing import Any

import polars as pl
from openpyxl import Workbook
from openpyxl.formatting.rule import ColorScaleRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from src.reports.base import ExcelCol, ExcelSchema


_CURRENCY_HINTS = ("amount", "revenue", "cost", "price", "margin", "usd",
                   "ext_inv_val", "ext_gm", "dm_usd", "sales", "value", "$",
                   "consol_sm", "ext_backlog_val", "total")
_PCT_HINTS = ("pct", "percent", "share")
_HEADER_FILL = PatternFill(start_color="FFEAEAEA", end_color="FFEAEAEA", fill_type="solid")
_HEADER_FONT = Font(bold=True)


# ---------------------------------------------------------------------------
# Auto-schema helpers
# ---------------------------------------------------------------------------

def _snake_to_title(name: str) -> str:
    parts = re.split(r"[_\s]+", name.strip())
    return " ".join(p.capitalize() if p else "" for p in parts).strip()


def _guess_fmt(col_name: str, dtype: pl.DataType) -> str | None:
    lower = col_name.lower()
    if any(h in lower for h in _PCT_HINTS):
        return "0.0%"
    if dtype in (pl.Float32, pl.Float64) and any(h in lower for h in _CURRENCY_HINTS):
        return "$#,##0.00"
    if dtype in (pl.Float32, pl.Float64):
        return "#,##0.00"
    if dtype in (pl.Int8, pl.Int16, pl.Int32, pl.Int64, pl.UInt32, pl.UInt64):
        return "#,##0"
    if dtype == pl.Date:
        return "YYYY-MM-DD"
    if dtype == pl.Datetime:
        return "YYYY-MM-DD HH:MM:SS"
    return None


def _auto_schema(df: pl.DataFrame) -> ExcelSchema:
    cols: list[ExcelCol] = []
    for name, dtype in zip(df.columns, df.dtypes):
        label = _snake_to_title(name)
        cols.append(ExcelCol(
            label=label,
            source_col=name,
            width=max(15, len(label) + 2),
            fmt=_guess_fmt(name, dtype),
        ))
    return ExcelSchema(columns=cols)


# ---------------------------------------------------------------------------
# Sheet writer
# ---------------------------------------------------------------------------

def _resolve_schema(df: pl.DataFrame, schema: ExcelSchema | None,
                    params: dict) -> ExcelSchema:
    """Return a concrete schema, filtering show_if and dropping missing cols."""
    if schema is None or (schema.columns is None and schema.sheets is None):
        schema = _auto_schema(df)
    if schema.columns is not None:
        filtered = []
        for col in schema.columns:
            if col.show_if is not None and not col.show_if(params):
                continue
            if col.source_col not in df.columns:
                # Skip columns the SQL didn't return — keeps the framework
                # tolerant to schema drift.
                continue
            filtered.append(col)
        schema = ExcelSchema(
            columns=filtered,
            sheet_name=schema.sheet_name,
            freeze_panes=schema.freeze_panes,
            autofilter=schema.autofilter,
            sheets=schema.sheets,
        )
    return schema


def _write_sheet(ws, df: pl.DataFrame, schema: ExcelSchema) -> None:
    cols = schema.columns or []
    # Header
    for c_idx, col in enumerate(cols, start=1):
        cell = ws.cell(row=1, column=c_idx, value=col.label)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = Alignment(horizontal="left")
        ws.column_dimensions[get_column_letter(c_idx)].width = col.width

    # Body — iterate polars rows once.  Materialise list of source cols.
    source_cols = [c.source_col for c in cols]
    if not source_cols:
        return
    rows = df.select(source_cols).iter_rows()
    for r_idx, row in enumerate(rows, start=2):
        for c_idx, (col, val) in enumerate(zip(cols, row), start=1):
            cell = ws.cell(row=r_idx, column=c_idx, value=_coerce(val))
            if col.fmt:
                cell.number_format = col.fmt

    # Header chrome
    if schema.freeze_panes:
        ws.freeze_panes = schema.freeze_panes
    if schema.autofilter and cols:
        last_col_letter = get_column_letter(len(cols))
        ws.auto_filter.ref = f"A1:{last_col_letter}{ws.max_row}"

    # Conditional formatting
    last_row = ws.max_row
    if last_row > 1:
        for c_idx, col in enumerate(cols, start=1):
            if col.conditional and col.conditional.get("type") == "color_scale":
                rng = f"{get_column_letter(c_idx)}2:{get_column_letter(c_idx)}{last_row}"
                rule = ColorScaleRule(
                    start_type="min",
                    start_color=col.conditional.get("min_color", "FFF8696B"),
                    mid_type="percentile",
                    mid_value=50,
                    mid_color=col.conditional.get("mid_color", "FFFFEB84"),
                    end_type="max",
                    end_color=col.conditional.get("max_color", "FF63BE7B"),
                )
                ws.conditional_formatting.add(rng, rule)


def _coerce(v: Any) -> Any:
    """openpyxl-friendly value coercion."""
    if v is None:
        return None
    # openpyxl rejects tz-aware datetimes -- strip tzinfo on the way out.
    if isinstance(v, datetime) and v.tzinfo is not None:
        return v.replace(tzinfo=None)
    if isinstance(v, time) and v.tzinfo is not None:
        return v.replace(tzinfo=None)
    # polars uses python primitives in iter_rows(), so most values pass through.
    return v


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def write_xlsx(df: pl.DataFrame, schema: ExcelSchema | None,
               params: dict, *, default_sheet: str = "Report") -> bytes:
    """Render `df` to xlsx bytes.

    Args:
        df:             polars DataFrame.
        schema:         ExcelSchema or None.  When None, an auto-schema is
                        derived from df.dtypes.
        params:         Report parameters dict (used for show_if filtering).
        default_sheet:  Fallback sheet name when the schema has none.

    Returns:
        xlsx file as bytes.
    """
    wb = Workbook()
    # Remove the default sheet — we'll add named sheets explicitly.
    default_ws = wb.active
    wb.remove(default_ws)

    schema = _resolve_schema(df, schema, params)

    if schema.sheets:
        for sheet_name, sheet_schema in schema.sheets:
            ws = wb.create_sheet(title=sheet_name[:31] or default_sheet)
            sheet_schema = _resolve_schema(df, sheet_schema, params)
            _write_sheet(ws, df, sheet_schema)
    else:
        sheet_name = (schema.sheet_name or default_sheet)[:31] or "Report"
        ws = wb.create_sheet(title=sheet_name)
        _write_sheet(ws, df, schema)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
