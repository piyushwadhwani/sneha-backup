from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb

if __package__ in {None, ""}:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from src.config_loader import load_settings
else:
    from .config_loader import load_settings


_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _sanitize_column_name(name: str) -> str:
    sanitized = re.sub(r"[^A-Za-z0-9]+", "_", str(name).strip().lower())
    sanitized = re.sub(r"_+", "_", sanitized).strip("_")
    if not sanitized:
        sanitized = "col"
    if sanitized[0].isdigit():
        sanitized = f"col_{sanitized}"
    return sanitized


def _table_columns(con: duckdb.DuckDBPyConnection, table_name: str) -> list[str]:
    rows = con.execute(f"PRAGMA table_info({_sql_literal(table_name)})").fetchall()
    return [str(row[1]) for row in rows]


def _create_sanitized_view(
    con: duckdb.DuckDBPyConnection,
    source_view: str,
    target_view: str,
) -> dict[str, str]:
    columns = _table_columns(con, source_view)
    aliases: list[str] = []
    used: dict[str, int] = {}
    col_map: dict[str, str] = {}

    for original in columns:
        base = _sanitize_column_name(original)
        suffix = used.get(base, 0)
        alias = base if suffix == 0 else f"{base}_{suffix + 1}"
        used[base] = suffix + 1
        aliases.append(f"{_quote_identifier(original)} AS {_quote_identifier(alias)}")
        col_map[original] = alias

    con.execute(f"DROP VIEW IF EXISTS {_safe_identifier(target_view)}")
    con.execute(
        f"CREATE VIEW {_safe_identifier(target_view)} AS SELECT {', '.join(aliases)} "
        f"FROM {_safe_identifier(source_view)}"
    )
    return col_map


def _first_existing_column(columns: list[str], candidates: tuple[str, ...]) -> str | None:
    index = {name.lower(): name for name in columns}
    for candidate in candidates:
        hit = index.get(candidate.lower())
        if hit:
            return hit
    return None


def _trimmed_column_expr(columns: list[str], candidates: tuple[str, ...], default: str = "NULL") -> str:
    col = _first_existing_column(columns, candidates)
    if col is None:
        return default
    return f"NULLIF(TRIM(CAST({_quote_identifier(col)} AS VARCHAR)), '')"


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


def _table_has_column(con: duckdb.DuckDBPyConnection, table_name: str, column_name: str) -> bool:
    rows = con.execute(f"PRAGMA table_info({_sql_literal(table_name)})").fetchall()
    return any(row[1] == column_name for row in rows)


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
            _register_view(result, "ytd_gl_by_category")


def run_transform(month: str | None = None, config: dict[str, Any] | None = None) -> TransformResult:
    config = config or load_settings()
    month = month or str(config.get("month", ""))

    # Read previously-hardcoded transform parameters from config.
    transform_cfg = config.get("transform", {})
    fx_rate: float = float(transform_cfg.get("fx_rate", 1.35))
    excel_data_sheet: str = str(transform_cfg.get("excel_data_sheet", "Sheet1"))

    con = duckdb.connect()
    result = TransformResult(con=con)

    print("Stage 0: Initializing DuckDB in-memory connection")
    con.execute("INSTALL spatial; LOAD spatial;")

    paths = config["paths"]
    raw_revenue_path = str(Path(paths["raw_revenue_path"]).resolve())
    raw_backlog_path = str(Path(paths["raw_backlog_path"]).resolve())
    raw_gl_path = str(Path(paths["raw_gl_path"]).resolve())

    snap_dir = Path(paths["snapshot_dir"]).resolve()
    item_group_path = snap_dir / "ItemGroupMapping.xlsx"

    if not item_group_path.exists():
        current_map = Path(paths.get("mappings_current", "")) if paths.get("mappings_current") else None
        if current_map:
            candidate = current_map / "ItemGroupMapping.xlsx"
            if candidate.exists():
                item_group_path = candidate

    print("Stage 1: Loading raw files and mapping snapshots as views")
    con.execute("DROP VIEW IF EXISTS raw_revenue_source")
    con.execute("DROP VIEW IF EXISTS raw_backlog_source")
    con.execute("DROP VIEW IF EXISTS raw_gl_source")
    con.execute("DROP VIEW IF EXISTS raw_revenue")
    con.execute("DROP VIEW IF EXISTS raw_backlog")
    con.execute("DROP VIEW IF EXISTS raw_gl")
    con.execute("DROP VIEW IF EXISTS map_customer_source")
    con.execute("DROP VIEW IF EXISTS map_account_source")
    con.execute("DROP VIEW IF EXISTS map_item_source")
    con.execute("DROP VIEW IF EXISTS map_site_source_raw")
    con.execute("DROP VIEW IF EXISTS map_item_group_source")
    con.execute("DROP VIEW IF EXISTS map_item_group_sanitized")
    con.execute("DROP VIEW IF EXISTS map_item_group")
    con.execute("DROP VIEW IF EXISTS map_customer")
    con.execute("DROP VIEW IF EXISTS map_account")
    con.execute("DROP VIEW IF EXISTS map_item")
    con.execute("DROP VIEW IF EXISTS map_site_source")
    con.execute("DROP VIEW IF EXISTS map_site")

    con.execute(
        f"""
        CREATE VIEW raw_revenue_source AS
        SELECT * FROM read_xlsx({_sql_literal(raw_revenue_path)}, header=True, sheet={_sql_literal(excel_data_sheet)})
        """
    )
    con.execute(
        f"""
        CREATE VIEW raw_backlog_source AS
        SELECT * FROM read_xlsx({_sql_literal(raw_backlog_path)}, header=True, sheet={_sql_literal(excel_data_sheet)})
        """
    )
    con.execute(
        f"""
        CREATE VIEW raw_gl_source AS
        SELECT * FROM read_xlsx({_sql_literal(raw_gl_path)}, header=True, sheet={_sql_literal(excel_data_sheet)})
        """
    )

    _create_sanitized_view(con, "raw_revenue_source", "raw_revenue")
    _create_sanitized_view(con, "raw_backlog_source", "raw_backlog")
    _create_sanitized_view(con, "raw_gl_source", "raw_gl")

    con.execute(
        f"""
        CREATE VIEW map_customer_source AS
        SELECT * FROM read_xlsx({_sql_literal(str(snap_dir / 'customer_mapping.xlsx'))}, header=True, sheet={_sql_literal(excel_data_sheet)})
        """
    )
    con.execute(
        f"""
        CREATE VIEW map_account_source AS
        SELECT * FROM read_xlsx({_sql_literal(str(snap_dir / 'account_mapping.xlsx'))}, header=True, sheet={_sql_literal(excel_data_sheet)})
        """
    )
    con.execute(
        f"""
        CREATE VIEW map_item_source AS
        SELECT * FROM read_xlsx({_sql_literal(str(snap_dir / 'item_mapping.xlsx'))}, header=True, sheet={_sql_literal(excel_data_sheet)})
        """
    )
    con.execute(
        f"""
        CREATE VIEW map_site_source_raw AS
        SELECT * FROM read_xlsx({_sql_literal(str(snap_dir / 'site_mapping.xlsx'))}, header=True, sheet={_sql_literal(excel_data_sheet)})
        """
    )

    _create_sanitized_view(con, "map_customer_source", "map_customer")
    _create_sanitized_view(con, "map_account_source", "map_account")
    _create_sanitized_view(con, "map_item_source", "map_item")
    _create_sanitized_view(con, "map_site_source_raw", "map_site_source")

    if item_group_path.exists():
        con.execute(
            f"""
            CREATE VIEW map_item_group_source AS
            SELECT * FROM read_xlsx({_sql_literal(str(item_group_path))}, header=True, sheet={_sql_literal(excel_data_sheet)})
            """
        )
        _create_sanitized_view(con, "map_item_group_source", "map_item_group_sanitized")
        item_group_columns = _table_columns(con, "map_item_group_sanitized")
        pc_expr = _trimmed_column_expr(item_group_columns, ("pc", "item_group", "itemgroup"))
        pg_expr = _trimmed_column_expr(item_group_columns, ("pg",))
        item_group_expr = _trimmed_column_expr(
            item_group_columns,
            ("item_group", "itemgroup", "item_group_name", "item_group_desc", "item_group_description"),
            default=pc_expr,
        )
        con.execute(
            f"""
            CREATE VIEW map_item_group AS
            SELECT DISTINCT
              {pc_expr} AS pc,
              {pg_expr} AS pg,
              {item_group_expr} AS item_group
            FROM map_item_group_sanitized
            WHERE {pc_expr} IS NOT NULL
            """
        )
    else:
        result.warnings.append(
            "ItemGroupMapping.xlsx not found in snapshot/current mappings. "
            "PC/PG/Item_Group enrichment will use raw values only."
        )
        con.execute(
            """
            CREATE VIEW map_item_group AS
            SELECT
              CAST(NULL AS VARCHAR) AS pc,
              CAST(NULL AS VARCHAR) AS pg,
              CAST(NULL AS VARCHAR) AS item_group
            WHERE 1 = 0
            """
        )

    site_has_reporting_currency = _table_has_column(con, "map_site_source", "reporting_currency")
    site_currency_expr = "TRIM(reporting_currency)"
    if not site_has_reporting_currency:
        site_currency_expr = "TRIM(currency)"

    con.execute(
        f"""
        CREATE VIEW map_site AS
        SELECT
          TRIM(site_code) AS site_code,
          TRIM(site_name) AS site_name,
          TRIM(region) AS region,
          TRIM(country) AS country,
          {site_currency_expr} AS reporting_currency
        FROM map_site_source
        """
    )

    for view_name in [
        "raw_revenue",
        "raw_backlog",
        "raw_gl",
        "map_customer",
        "map_account",
        "map_item",
        "map_item_group",
        "map_site",
    ]:
        _register_view(result, view_name)

    print("Stage 2: Building staged tables (cast + clean)")
    con.execute("DROP TABLE IF EXISTS staged_revenue")
    con.execute("DROP TABLE IF EXISTS staged_backlog")
    con.execute("DROP TABLE IF EXISTS staged_gl")

    revenue_columns = _table_columns(con, "raw_revenue")
    pc_raw_expr = _trimmed_column_expr(revenue_columns, ("pc", "item_group", "itemgroup"))
    item_group_raw_expr = _trimmed_column_expr(
        revenue_columns,
        ("item_group", "itemgroup", "item_group_name", "item_group_desc", "item_group_description"),
        default=pc_raw_expr,
    )
    con.execute(
        f"""
        CREATE TABLE staged_revenue AS
        SELECT
          TRY_CAST(date AS DATE) AS date,
          TRIM(customer_code) AS customer_code,
          TRIM(item_code) AS item_code,
          TRIM(site_code) AS site_code,
          {pc_raw_expr} AS pc_raw,
          {item_group_raw_expr} AS item_group_raw,
          TRY_CAST(revenue_amount AS DOUBLE) AS revenue_amount,
          TRY_CAST(quantity AS INTEGER) AS quantity,
          TRIM(currency) AS currency,
          TRIM(order_number) AS order_number,
          CURRENT_TIMESTAMP AS load_timestamp
        FROM raw_revenue
        WHERE date IS NOT NULL AND revenue_amount IS NOT NULL
        """
    )
    con.execute(
        """
        CREATE TABLE staged_backlog AS
        SELECT
          TRY_CAST(snapshot_date AS DATE) AS snapshot_date,
          TRIM(customer_code) AS customer_code,
          TRIM(item_code) AS item_code,
          TRIM(site_code) AS site_code,
          TRY_CAST(order_value AS DOUBLE) AS order_value,
          TRY_CAST(quantity AS INTEGER) AS quantity,
          TRY_CAST(expected_ship_date AS DATE) AS expected_ship_date,
          TRIM(order_number) AS order_number,
          CURRENT_TIMESTAMP AS load_timestamp
        FROM raw_backlog
        WHERE snapshot_date IS NOT NULL AND order_value IS NOT NULL
        """
    )
    con.execute(
        """
        CREATE TABLE staged_gl AS
        SELECT
          TRY_CAST(date AS DATE) AS date,
          TRIM(account_code) AS account_code,
          TRIM(description) AS description,
          TRY_CAST(debit AS DOUBLE) AS debit,
          TRY_CAST(credit AS DOUBLE) AS credit,
          TRIM(reference) AS reference,
          TRIM(period) AS period,
          TRIM(journal_type) AS journal_type,
          CURRENT_TIMESTAMP AS load_timestamp
        FROM raw_gl
        WHERE date IS NOT NULL AND debit IS NOT NULL AND credit IS NOT NULL
        """
    )

    for table_name in ["staged_revenue", "staged_backlog", "staged_gl"]:
        _register_table(result, con, table_name)

    print("Stage 3: Building curated tables (joins + calculated columns)")
    con.execute("DROP TABLE IF EXISTS curated_revenue")
    con.execute("DROP TABLE IF EXISTS curated_backlog")
    con.execute("DROP TABLE IF EXISTS curated_gl")

    con.execute(
        f"""
        CREATE TABLE curated_revenue AS
        SELECT
          r.date,
          r.order_number,
          r.customer_code,
          c.customer_name,
          c.region AS customer_region,
          c.segment AS customer_segment,
          r.item_code,
          i.item_name,
          COALESCE(ig.pc, r.pc_raw) AS pc,
          ig.pg AS pg,
          COALESCE(ig.item_group, r.item_group_raw, r.pc_raw) AS item_group,
          i.product_family,
          i.product_line,
          r.site_code,
          s.site_name,
          s.region AS site_region,
          s.country,
          s.reporting_currency,
          r.revenue_amount,
          r.quantity,
          r.currency AS transaction_currency,
          CASE
            WHEN r.currency != s.reporting_currency THEN r.revenue_amount * {fx_rate!r}
            ELSE r.revenue_amount
          END AS revenue_reporting_currency,
          DATE_TRUNC('month', r.date) AS report_month,
          EXTRACT(QUARTER FROM r.date) AS fiscal_quarter,
          EXTRACT(YEAR FROM r.date) AS fiscal_year,
          CASE WHEN c.customer_name IS NULL THEN 'UNMAPPED' ELSE 'OK' END AS mapping_status
        FROM staged_revenue r
        LEFT JOIN map_customer c USING (customer_code)
        LEFT JOIN map_item i USING (item_code)
        LEFT JOIN map_item_group ig ON r.pc_raw = ig.pc
        LEFT JOIN map_site s USING (site_code)
        """
    )

    con.execute(
        """
        CREATE TABLE curated_backlog AS
        SELECT
          b.snapshot_date,
          b.order_number,
          b.customer_code,
          c.customer_name,
          c.region AS customer_region,
          c.segment AS customer_segment,
          b.item_code,
          i.item_name,
          i.product_family,
          i.product_line,
          b.site_code,
          s.site_name,
          s.region AS site_region,
          s.country,
          s.reporting_currency,
          b.order_value,
          b.quantity,
          b.expected_ship_date,
          DATEDIFF('day', b.snapshot_date, b.expected_ship_date) AS backlog_age_days,
          DATE_TRUNC('month', b.snapshot_date) AS report_month,
          EXTRACT(QUARTER FROM b.snapshot_date) AS fiscal_quarter,
          EXTRACT(YEAR FROM b.snapshot_date) AS fiscal_year,
          CASE
            WHEN c.customer_name IS NULL OR i.item_name IS NULL OR s.site_name IS NULL THEN 'UNMAPPED'
            ELSE 'OK'
          END AS mapping_status
        FROM staged_backlog b
        LEFT JOIN map_customer c USING (customer_code)
        LEFT JOIN map_item i USING (item_code)
        LEFT JOIN map_site s USING (site_code)
        """
    )

    con.execute(
        """
        CREATE TABLE curated_gl AS
        SELECT
          g.date,
          g.account_code,
          a.account_name,
          a.category,
          a.subcategory,
          g.description,
          g.debit,
          g.credit,
          g.credit - g.debit AS net_amount,
          a.category = 'Revenue' AS is_revenue,
          g.reference,
          g.period,
          g.journal_type,
          DATE_TRUNC('month', g.date) AS report_month,
          EXTRACT(QUARTER FROM g.date) AS fiscal_quarter,
          EXTRACT(YEAR FROM g.date) AS fiscal_year,
          CASE WHEN a.account_name IS NULL THEN 'UNMAPPED' ELSE 'OK' END AS mapping_status
        FROM staged_gl g
        LEFT JOIN map_account a USING (account_code)
        """
    )

    # Compatibility aliases so cumulative config table names can resolve to curated tables.
    con.execute("CREATE OR REPLACE VIEW curated_order_backlog AS SELECT * FROM curated_backlog")
    con.execute("CREATE OR REPLACE VIEW curated_gl_transactions AS SELECT * FROM curated_gl")
    _register_view(result, "curated_order_backlog")
    _register_view(result, "curated_gl_transactions")

    for table_name in ["curated_revenue", "curated_backlog", "curated_gl"]:
        _register_table(result, con, table_name)

    _collect_unmapped_warnings(con, result)

    print("Stage 4: Creating monthly summary views")
    con.execute("DROP VIEW IF EXISTS revenue_by_customer")
    con.execute("DROP VIEW IF EXISTS revenue_by_product")
    con.execute("DROP VIEW IF EXISTS revenue_by_region")
    con.execute("DROP VIEW IF EXISTS gl_summary")

    con.execute(
        """
        CREATE VIEW revenue_by_customer AS
        SELECT
          customer_name,
          customer_segment,
          customer_region,
          SUM(revenue_amount) AS total_revenue,
          SUM(revenue_reporting_currency) AS total_revenue_reporting,
          SUM(quantity) AS total_quantity,
          COUNT(DISTINCT order_number) AS order_count,
          SUM(revenue_amount) / NULLIF(COUNT(DISTINCT order_number), 0) AS avg_order_value
        FROM curated_revenue
        GROUP BY customer_name, customer_segment, customer_region
        ORDER BY total_revenue DESC
        """
    )
    con.execute(
        """
        CREATE VIEW revenue_by_product AS
        SELECT
          product_family,
          product_line,
          SUM(revenue_amount) AS total_revenue,
          SUM(revenue_reporting_currency) AS total_revenue_reporting,
          SUM(quantity) AS total_quantity,
          COUNT(DISTINCT order_number) AS order_count
        FROM curated_revenue
        GROUP BY product_family, product_line
        ORDER BY total_revenue DESC
        """
    )
    con.execute(
        """
        CREATE VIEW revenue_by_region AS
        SELECT
          customer_region,
          SUM(revenue_amount) AS total_revenue,
          SUM(revenue_reporting_currency) AS total_revenue_reporting,
          SUM(quantity) AS total_quantity,
          SUM(revenue_amount) / NULLIF(SUM(SUM(revenue_amount)) OVER (), 0) AS pct_of_total
        FROM curated_revenue
        GROUP BY customer_region
        ORDER BY total_revenue DESC
        """
    )
    con.execute(
        """
        CREATE VIEW gl_summary AS
        SELECT
          category,
          subcategory,
          SUM(debit) AS total_debit,
          SUM(credit) AS total_credit,
          SUM(net_amount) AS total_net_amount,
          COUNT(*) AS transaction_count
        FROM curated_gl
        GROUP BY category, subcategory
        ORDER BY category, subcategory
        """
    )

    for view_name in ["revenue_by_customer", "revenue_by_product", "revenue_by_region", "gl_summary"]:
        _register_view(result, view_name)

    print("Stage 5: Building cumulative datasets")
    build_cumulative_tables(con, month, config, result)

    print("Stage 6: Computing control totals")
    result.control_totals["month_revenue"] = _coalesce_sum(con, "curated_revenue", "revenue_amount")
    result.control_totals["month_revenue_reporting"] = _coalesce_sum(
        con, "curated_revenue", "revenue_reporting_currency"
    )
    result.control_totals["month_backlog_value"] = _coalesce_sum(con, "curated_backlog", "order_value")
    result.control_totals["month_gl_debits"] = _coalesce_sum(con, "curated_gl", "debit")
    result.control_totals["month_gl_credits"] = _coalesce_sum(con, "curated_gl", "credit")

    print("Transform summary")
    print(f"  Tables: {len(result.table_names)}")
    print(f"  Views: {len(result.view_names)}")
    print(f"  Warnings: {len(result.warnings)}")
    for name in result.table_names:
        print(f"    {name}: {result.row_counts.get(name, 0)} rows")

    return result


if __name__ == "__main__":
    loaded = load_settings()
    run_transform(loaded.get("month"), loaded)
