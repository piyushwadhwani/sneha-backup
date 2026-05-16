"""
Shared DuckDB transform utilities.

These helpers were previously embedded in transform.py.  They have been
extracted here so run_sqlmesh.py can import them without depending on the
deprecated transform.py module.

Do not add new business logic here.  New transformation work belongs in
SQLMesh models under src/sqlmesh_project/models/.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import duckdb


_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass
class TransformResult:
    con: object
    table_names: list[str] = field(default_factory=list)
    view_names: list[str] = field(default_factory=list)
    row_counts: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    control_totals: dict[str, float] = field(default_factory=dict)


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _safe_identifier(value: str) -> str:
    if not _IDENTIFIER_RE.fullmatch(value):
        raise ValueError(f"Unsafe SQL identifier: {value!r}")
    return value


def _register_table(
    result: TransformResult,
    con: duckdb.DuckDBPyConnection,
    table_name: str,
) -> None:
    count = _fetch_scalar(
        con,
        f"SELECT COUNT(*) FROM {_safe_identifier(table_name)}",
        default=0,
    ) or 0
    if table_name not in result.table_names:
        result.table_names.append(table_name)
    result.row_counts[table_name] = int(count)


def _register_view(result: TransformResult, view_name: str) -> None:
    if view_name not in result.view_names:
        result.view_names.append(view_name)


def _fetch_scalar(
    con: duckdb.DuckDBPyConnection,
    query: str,
    params: list[Any] | None = None,
    default: Any = None,
) -> Any:
    row = con.execute(query, params or []).fetchone()
    if not row:
        return default
    return row[0]


def _coalesce_sum(
    con: duckdb.DuckDBPyConnection,
    table_name: str,
    column_name: str,
) -> float:
    value = _fetch_scalar(
        con,
        f"SELECT COALESCE(SUM({_safe_identifier(column_name)}), 0)"
        f" FROM {_safe_identifier(table_name)}",
        default=0,
    )
    return float(value or 0)


def _collect_unmapped_warnings(
    con: duckdb.DuckDBPyConnection,
    result: TransformResult,
) -> None:
    checks = [
        ("curated_revenue", "customer_code"),
        ("curated_backlog", "order_number"),
        ("curated_gl", "account_code"),
    ]
    for table_name, sample_col in checks:
        count = _fetch_scalar(
            con,
            f"SELECT COUNT(*) FROM {_safe_identifier(table_name)}"
            f" WHERE mapping_status = 'UNMAPPED'",
            default=0,
        )
        if not count:
            continue

        sample = _fetch_scalar(
            con,
            f"""
            SELECT STRING_AGG(CAST({_safe_identifier(sample_col)} AS VARCHAR), ', ')
            FROM (
              SELECT DISTINCT {_safe_identifier(sample_col)}
              FROM {_safe_identifier(table_name)}
              WHERE mapping_status = 'UNMAPPED'
              ORDER BY {_safe_identifier(sample_col)}
              LIMIT 5
            ) t
            """,
            default="",
        )

        sample_suffix = f" Sample keys: {sample}." if sample else ""
        result.warnings.append(
            f"{table_name}: {int(count)} rows are UNMAPPED.{sample_suffix}"
        )
