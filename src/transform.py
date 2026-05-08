"""
DEPRECATED — legacy all-in-one DuckDB transform.

The active pipeline uses src/run_sqlmesh.py (SQLMesh + Polars + DuckDB).
This module is kept only as:
  1. A library of shared utilities imported by run_sqlmesh.py:
       TransformResult, _register_table, _register_view,
       _fetch_scalar, _sql_literal, _safe_identifier, _IDENTIFIER_RE,
       _coalesce_sum, _collect_unmapped_warnings, build_cumulative_tables
  2. A last-resort import fallback in run.py (if sqlmesh fails to import).

Do NOT add new business logic here.
For new transformation work, add SQLMesh models to src/sqlmesh_project/models/.
"""
from __future__ import annotations

import re
import warnings
from dataclasses import dataclass, field
from pathlib import Path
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
        raise ValueError(f"Unsafe SQL identifier: {value}")
    return value


def _register_table(result: TransformResult, con: duckdb.DuckDBPyConnection, table_name: str) -> None:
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


def _coalesce_sum(con: duckdb.DuckDBPyConnection, table_name: str, column_name: str) -> float:
    value = _fetch_scalar(
        con,
        f"SELECT COALESCE(SUM({_safe_identifier(column_name)}), 0) FROM {_safe_identifier(table_name)}",
        default=0,
    )
    return float(value or 0)


def _collect_unmapped_warnings(con: duckdb.DuckDBPyConnection, result: TransformResult) -> None:
    checks = [
        ("curated_revenue", "customer_code"),
        ("curated_backlog", "order_number"),
        ("curated_gl", "account_code"),
    ]
    for table_name, sample_col in checks:
        count = _fetch_scalar(
            con,
            f"SELECT COUNT(*) FROM {_safe_identifier(table_name)} WHERE mapping_status = 'UNMAPPED'",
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


def build_cumulative_tables(
    con: duckdb.DuckDBPyConnection,
    month: str,
    config: dict,
    result: TransformResult,
) -> None:
    cumulative_cfg = config.get("cumulative", {})
    year, month_num = int(month[:4]), int(month[5:7])
    finalized_root = Path(config["paths"]["finalized_root"])

    for table_name, cfg in cumulative_cfg.items():
        if not cfg.get("enabled"):
            continue

        safe_table_name = _safe_identifier(table_name)
        curated_table = f"curated_{safe_table_name}"

        exists = _fetch_scalar(
            con,
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = ?",
            [curated_table],
            default=0,
        )
        if not exists:
            result.warnings.append(f"Cumulative skipped for '{table_name}': table not found.")
            continue

        ytd_start = cfg.get("ytd_start", f"{year:04d}-01")
        sy, sm = int(ytd_start[:4]), int(ytd_start[5:7])
        finalized_paths: list[str] = []
        missing_months: list[str] = []

        y, m = sy, sm
        while (y, m) < (year, month_num):
            path = finalized_root / f"{y:04d}" / f"{m:02d}" / f"{safe_table_name}.parquet"
            if path.exists():
                finalized_paths.append(str(path))
            else:
                missing_months.append(f"{y:04d}-{m:02d}")

            m += 1
            if m > 12:
                m, y = 1, y + 1

        if missing_months:
            result.warnings.append(
                f"Cumulative '{table_name}': finalized data MISSING for: "
                + ", ".join(missing_months)
                + ". Use menu option 3 (Finalize month) to include them."
            )

        union_parts = [f"SELECT * FROM read_parquet({_sql_literal(p)})" for p in finalized_paths]
        union_parts.append(f"SELECT * FROM {_safe_identifier(curated_table)}")

        cumulative_table = f"cumulative_{safe_table_name}"
        con.execute(f"DROP TABLE IF EXISTS {_safe_identifier(cumulative_table)}")
        con.execute(
            f"CREATE TABLE {_safe_identifier(cumulative_table)} AS " + " UNION ALL ".join(union_parts)
        )

        _register_table(result, con, cumulative_table)

        if table_name == "revenue":
            con.execute(
                f"""
                CREATE OR REPLACE VIEW ytd_revenue_by_customer AS
                SELECT
                  customer_name,
                  customer_segment,
                  customer_region,
                  SUM(revenue_amount) AS total_revenue_ytd,
                  SUM(revenue_reporting_currency) AS total_revenue_reporting_ytd,
                  COUNT(DISTINCT order_number) AS order_count_ytd,
                  COUNT(DISTINCT report_month) AS months_active
                FROM {_safe_identifier(cumulative_table)}
                GROUP BY customer_name, customer_segment, customer_region
                ORDER BY total_revenue_ytd DESC
                """
            )
            con.execute(
                f"""
                CREATE OR REPLACE VIEW ytd_revenue_by_product AS
                SELECT
                  product_family,
                  product_line,
                  SUM(revenue_amount) AS total_revenue_ytd,
                  SUM(quantity) AS total_quantity_ytd,
                  COUNT(DISTINCT report_month) AS months_with_sales
                FROM {_safe_identifier(cumulative_table)}
                GROUP BY product_family, product_line
                ORDER BY total_revenue_ytd DESC
                """
            )
            con.execute(
                f"""
                CREATE OR REPLACE VIEW ytd_revenue_by_month AS
                SELECT
                  report_month,
                  SUM(revenue_amount) AS monthly_revenue,
                  SUM(SUM(revenue_amount)) OVER (ORDER BY report_month) AS cumulative_revenue,
                  COUNT(DISTINCT order_number) AS orders
                FROM {_safe_identifier(cumulative_table)}
                GROUP BY report_month
                ORDER BY report_month
                """
            )

            _register_view(result, "ytd_revenue_by_customer")
            _register_view(result, "ytd_revenue_by_product")
            _register_view(result, "ytd_revenue_by_month")

            result.control_totals["ytd_revenue"] = _coalesce_sum(con, cumulative_table, "revenue_amount")
            result.control_totals["ytd_revenue_reporting"] = _coalesce_sum(
                con, cumulative_table, "revenue_reporting_currency"
            )

        elif table_name == "gl_transactions":
            has_subcategory = bool(
                _fetch_scalar(
                    con,
                    """
                    SELECT COUNT(*)
                    FROM information_schema.columns
                    WHERE table_name = ? AND column_name = 'subcategory'
                    """,
                    [cumulative_table],
                    default=0,
                )
            )

            if has_subcategory:
                con.execute(
                    f"""
                    CREATE OR REPLACE VIEW ytd_gl_by_category AS
                    SELECT
                      category,
                      subcategory,
                      report_month,
                      SUM(debit) AS total_debit,
                      SUM(credit) AS total_credit,
                      SUM(net_amount) AS net_amount,
                      SUM(SUM(net_amount)) OVER (
                        PARTITION BY category, subcategory ORDER BY report_month
                      ) AS cumulative_net
                    FROM {_safe_identifier(cumulative_table)}
                    GROUP BY category, subcategory, report_month
                    ORDER BY category, subcategory, report_month
                    """
                )
            else:
                con.execute(
                    f"""
                    CREATE OR REPLACE VIEW ytd_gl_by_category AS
                    SELECT
                      category,
                      CAST(NULL AS VARCHAR) AS subcategory,
                      report_month,
                      SUM(debit) AS total_debit,
                      SUM(credit) AS total_credit,
                      SUM(net_amount) AS net_amount,
                      SUM(SUM(net_amount)) OVER (
                        PARTITION BY category ORDER BY report_month
                      ) AS cumulative_net
                    FROM {_safe_identifier(cumulative_table)}
                    GROUP BY category, report_month
                    ORDER BY category, report_month
                    """
                )
            _register_view(result, "ytd_gl_by_category")


def run_transform(month: str | None = None, config: dict[str, Any] | None = None) -> TransformResult:
    """DEPRECATED: use run_sqlmesh.run_sqlmesh_transform instead.

    This function is kept only so that run.py's fallback import succeeds when
    sqlmesh is unavailable.  Calling it will raise a clear error directing
    the user to install the required packages.
    """
    warnings.warn(
        "run_transform() is deprecated.  The pipeline now uses SQLMesh via "
        "run_sqlmesh.run_sqlmesh_transform().  If you see this message, "
        "sqlmesh or polars failed to import.  "
        "Run: pip install -r requirements.txt",
        DeprecationWarning,
        stacklevel=2,
    )
    raise RuntimeError(
        "The legacy DuckDB-only pipeline has been removed.  "
        "Install sqlmesh and polars with: pip install -r requirements.txt"
    )
