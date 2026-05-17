from __future__ import annotations

import re
from pathlib import Path

import duckdb

# (path, yyyymm, is_finalized, source_version)
_RevSource = tuple[str, str, bool, str]
# (path, yyyymm)
_IcSource = tuple[str, str]


def _db_path() -> Path:
    return Path("data/reporting/reporting.db")


def build_reporting_db(
    config: dict,
    include_months: list[str] | None = None,
) -> None:
    """
    Build or incrementally update data/reporting/reporting.db.

    Source resolution per month (priority order):
      1. data/finalized/YYYY/MM/mart_sqldb.parquet  → is_finalized=TRUE, source_version='finalized'
      2. data/curated/YYYY/MM/v{highest}/mart_sqldb.parquet → is_finalized=FALSE, source_version='curated/v{N}'
      3. Skip if neither exists.

    Parameters
    ----------
    config
        Pipeline config dict.
    include_months
        Optional list of YYYY-MM strings. When provided, only those months are
        updated (DELETE + re-insert) and the rest of the DB is left untouched.
        When None, the DB is rebuilt from scratch scanning ytd_start → report month.
    """
    paths = config.get("paths", {})
    finalized_root = Path(paths.get("finalized_root", "data/finalized"))
    curated_root   = Path(paths.get("curated_root",   "data/curated"))

    month            = config.get("month", "")
    ytd_start_month  = paths.get("ytd_start_month", f"{month[:4]}-01")
    report_yyyymm    = month.replace("-", "")
    ytd_start_yyyymm = ytd_start_month.replace("-", "")

    scan_yyyymm = (
        [m.replace("-", "") for m in include_months]
        if include_months is not None
        else _month_range(ytd_start_yyyymm, report_yyyymm)
    )

    rev_sources, ic_sources = _resolve_sources(
        scan_yyyymm, finalized_root, curated_root, report_yyyymm=report_yyyymm
    )

    reporting_dir = _db_path().parent
    reporting_dir.mkdir(parents=True, exist_ok=True)
    db_path = _db_path()

    incremental = include_months is not None and db_path.exists()

    if not incremental and db_path.exists():
        db_path.unlink()

    con = duckdb.connect(str(db_path))
    try:
        if incremental:
            _delete_months(con, scan_yyyymm)
            _insert_revenue(con, rev_sources)
            _insert_item_cost(con, ic_sources)
        else:
            _create_revenue_table(con, rev_sources)
            _create_item_cost_table(con, ic_sources)

        _create_views(con, ytd_start_yyyymm, report_yyyymm)
        _update_meta(con)

        ytd_csv = reporting_dir / "curated_revenue_ytd.csv"
        con.execute(
            f"COPY curated_revenue_ytd TO '{ytd_csv.as_posix()}' (HEADER, DELIMITER ',')"
        )
    finally:
        con.close()

    fin_count = sum(1 for _, _, is_fin, _ in rev_sources if is_fin)
    cur_count = len(rev_sources) - fin_count
    print(
        f"  [reporting_db] {db_path}: "
        f"{len(rev_sources)} revenue months "
        f"({fin_count} finalized, {cur_count} curated), "
        f"{len(ic_sources)} item_cost months, "
        f"curated_revenue_ytd ({ytd_start_yyyymm}–{report_yyyymm})"
    )


def query_reporting_db(sql: str, config: dict):
    """Open reporting.db read-only, execute *sql*, return a pandas DataFrame."""
    db = _db_path()
    if not db.exists():
        raise FileNotFoundError(
            f"reporting.db not found at {db}. Run run_finalize() to build it."
        )
    con = duckdb.connect(str(db), read_only=True)
    try:
        return con.execute(sql).df()
    finally:
        con.close()


# ── source resolution ─────────────────────────────────────────────────────────

def _month_range(start_yyyymm: str, end_yyyymm: str) -> list[str]:
    months: list[str] = []
    sy, sm = int(start_yyyymm[:4]), int(start_yyyymm[4:])
    ey, em = int(end_yyyymm[:4]),   int(end_yyyymm[4:])
    y, m = sy, sm
    while (y, m) <= (ey, em):
        months.append(f"{y:04d}{m:02d}")
        m += 1
        if m > 12:
            m, y = 1, y + 1
    return months


def _resolve_sources(
    scan_yyyymm: list[str],
    finalized_root: Path,
    curated_root: Path,
    report_yyyymm: str | None = None,
) -> tuple[list[_RevSource], list[_IcSource]]:
    rev_sources: list[_RevSource] = []
    ic_sources:  list[_IcSource]  = []

    # item_cost.parquet lives under data/prepared/ (it is consumed by SQLMesh
    # staging, not curated). Fall back to prepared/ when finalized is absent
    # so the reporting DB has item costs for the current month even before
    # finalize copies them over.
    prepared_root = Path("data") / "prepared"

    for yyyymm in scan_yyyymm:
        year, mm = yyyymm[:4], yyyymm[4:]

        # Revenue source priority:
        #   * Current report month: prefer the latest curated v{N} parquet over
        #     the finalized parquet. The finalize step snapshots the curated
        #     output at a point in time and never re-runs on its own; so if a
        #     misship ledger entry is added (or the model is updated) after a
        #     finalize, the freshly rebuilt curated/v{N+1}/mart_sqldb.parquet
        #     is the authoritative version. Without this, reporting.db would
        #     keep showing pre-deferral inv_yyyymm values until the user
        #     remembers to re-finalize.
        #   * Prior YTD months: finalized first (immutable), curated fallback.
        is_current = (report_yyyymm is not None and yyyymm == report_yyyymm)
        fin_rev = finalized_root / year / mm / "mart_sqldb.parquet"
        cur_path = _find_highest_curated(curated_root / year / mm)
        if is_current and cur_path is not None:
            ver = cur_path.parent.name  # e.g. "v5"
            rev_sources.append((cur_path.as_posix(), yyyymm, False, f"curated/{ver}"))
        elif fin_rev.is_file():
            rev_sources.append((fin_rev.as_posix(), yyyymm, True, "finalized"))
        elif cur_path is not None:
            ver = cur_path.parent.name
            rev_sources.append((cur_path.as_posix(), yyyymm, False, f"curated/{ver}"))

        # Item cost: finalized first, prepared/ as fallback so the table is
        # populated even before finalize runs.
        fin_ic = finalized_root / year / mm / "item_cost.parquet"
        prep_ic = prepared_root / year / mm / "item_cost.parquet"
        if fin_ic.is_file():
            ic_sources.append((fin_ic.as_posix(), yyyymm))
        elif prep_ic.is_file():
            ic_sources.append((prep_ic.as_posix(), yyyymm))

    return rev_sources, ic_sources


def _find_highest_curated(month_dir: Path) -> Path | None:
    """Return the mart_sqldb.parquet from the highest v{N} subfolder, or None."""
    if not month_dir.is_dir():
        return None
    best_n    = -1
    best_path: Path | None = None
    for vdir in month_dir.iterdir():
        if not vdir.is_dir():
            continue
        m = re.fullmatch(r"v(\d+)", vdir.name)
        if not m:
            continue
        parquet = vdir / "mart_sqldb.parquet"
        if parquet.is_file():
            n = int(m.group(1))
            if n > best_n:
                best_n, best_path = n, parquet
    return best_path


# ── table creation (full rebuild) ─────────────────────────────────────────────

def _create_revenue_table(con: duckdb.DuckDBPyConnection, sources: list[_RevSource]) -> None:
    if not sources:
        con.execute(
            "CREATE TABLE all_revenue "
            "(finalized_yyyymm VARCHAR, is_finalized BOOLEAN, source_version VARCHAR)"
        )
        return
    parts = [
        f"SELECT *, '{yyyymm}' AS finalized_yyyymm, "
        f"{'TRUE' if is_fin else 'FALSE'} AS is_finalized, "
        f"'{src_ver}' AS source_version "
        f"FROM read_parquet('{path}')"
        for path, yyyymm, is_fin, src_ver in sources
    ]
    # UNION ALL BY NAME aligns columns across sources whose schemas drifted
    # over time (e.g. older finalized parquets predate the misship_flag /
    # original_inv_yyyymm columns added when the misship ledger shipped).
    con.execute("CREATE TABLE all_revenue AS\n" + "\nUNION ALL BY NAME\n".join(parts))


def _create_item_cost_table(con: duckdb.DuckDBPyConnection, sources: list[_IcSource]) -> None:
    if not sources:
        con.execute("CREATE TABLE all_item_cost (finalized_yyyymm VARCHAR)")
        return
    parts = [
        f"SELECT *, '{yyyymm}' AS finalized_yyyymm FROM read_parquet('{path}')"
        for path, yyyymm in sources
    ]
    con.execute("CREATE TABLE all_item_cost AS\n" + "\nUNION ALL BY NAME\n".join(parts))


# ── incremental helpers ───────────────────────────────────────────────────────

def _delete_months(con: duckdb.DuckDBPyConnection, months: list[str]) -> None:
    for m in months:
        con.execute("DELETE FROM all_revenue   WHERE finalized_yyyymm = ?", [m])
        con.execute("DELETE FROM all_item_cost WHERE finalized_yyyymm = ?", [m])


def _existing_columns(con: duckdb.DuckDBPyConnection, table: str) -> dict[str, str]:
    rows = con.execute(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_name = ?",
        [table],
    ).fetchall()
    return {r[0]: r[1] for r in rows}


def _align_schema_from_parquet(
    con: duckdb.DuckDBPyConnection, table: str, parquet_path: str
) -> None:
    """ALTER the target table to add any columns present in *parquet_path* but
    missing from *table*. Required for incremental inserts when an older
    snapshot of the DB was created before some columns existed in the source
    parquets (e.g. misship_flag added when the misship ledger shipped).
    """
    existing = _existing_columns(con, table)
    src_cols = con.execute(
        f"SELECT column_name, column_type FROM (DESCRIBE SELECT * FROM "
        f"read_parquet('{parquet_path}')) AS d"
    ).fetchall()
    for col_name, col_type in src_cols:
        if col_name not in existing:
            con.execute(f'ALTER TABLE {table} ADD COLUMN "{col_name}" {col_type}')
            existing[col_name] = col_type


def _insert_revenue(con: duckdb.DuckDBPyConnection, sources: list[_RevSource]) -> None:
    # INSERT BY NAME aligns each source's columns to the existing all_revenue
    # schema, filling missing columns with NULL. Required because finalized
    # parquets from older months may lack columns added in later mart_sqldb
    # revisions (e.g. misship_flag, original_inv_yyyymm).
    for path, yyyymm, is_fin, src_ver in sources:
        _align_schema_from_parquet(con, "all_revenue", path)
        con.execute(
            f"INSERT INTO all_revenue BY NAME "
            f"SELECT *, '{yyyymm}' AS finalized_yyyymm, "
            f"{'TRUE' if is_fin else 'FALSE'} AS is_finalized, "
            f"'{src_ver}' AS source_version "
            f"FROM read_parquet('{path}')"
        )


def _insert_item_cost(con: duckdb.DuckDBPyConnection, sources: list[_IcSource]) -> None:
    for path, yyyymm in sources:
        _align_schema_from_parquet(con, "all_item_cost", path)
        con.execute(
            f"INSERT INTO all_item_cost BY NAME "
            f"SELECT *, '{yyyymm}' AS finalized_yyyymm FROM read_parquet('{path}')"
        )


# ── views ─────────────────────────────────────────────────────────────────────

def _create_views(con: duckdb.DuckDBPyConnection, ytd_start: str, report: str) -> None:
    ytd_start_py = str(int(ytd_start) - 100)
    report_py    = str(int(report)    - 100)

    # SELECT * propagates is_finalized and source_version from all_revenue
    con.execute(f"""
        CREATE OR REPLACE VIEW curated_revenue_ytd AS
        SELECT * FROM all_revenue
        WHERE finalized_yyyymm >= '{ytd_start}'
          AND finalized_yyyymm <= '{report}'
    """)

    # MIN(is_finalized): FALSE if any row in the group is non-finalized
    con.execute("""
        CREATE OR REPLACE VIEW trend_revenue_by_month AS
        SELECT
            finalized_yyyymm,
            oem_re,
            prod_series_re,
            wh_re,
            MIN(is_finalized)  AS is_finalized,
            SUM(ext_inv_val)   AS total_ext_inv_val,
            SUM(consol_sm_usd) AS total_consol_sm,
            SUM(dm_usd)        AS total_dm,
            SUM(qty_invoiced)  AS total_qty,
            COUNT(*)           AS row_count
        FROM all_revenue
        GROUP BY finalized_yyyymm, oem_re, prod_series_re, wh_re
        ORDER BY finalized_yyyymm, oem_re, prod_series_re, wh_re
    """)

    con.execute(f"""
        CREATE OR REPLACE VIEW trend_revenue_by_customer AS
        SELECT
            end_cust,
            oem_re,
            billto_cust_name_re,
            channel,
            MIN(is_finalized)  AS is_finalized,
            SUM(CASE WHEN finalized_yyyymm >= '{ytd_start}' AND finalized_yyyymm <= '{report}'
                     THEN ext_inv_val   ELSE 0 END) AS ytd_ext_inv_val,
            SUM(CASE WHEN finalized_yyyymm >= '{ytd_start}' AND finalized_yyyymm <= '{report}'
                     THEN consol_sm_usd ELSE 0 END) AS ytd_consol_sm,
            SUM(CASE WHEN finalized_yyyymm >= '{ytd_start_py}' AND finalized_yyyymm <= '{report_py}'
                     THEN ext_inv_val   ELSE 0 END) AS py_ext_inv_val,
            SUM(CASE WHEN finalized_yyyymm >= '{ytd_start_py}' AND finalized_yyyymm <= '{report_py}'
                     THEN consol_sm_usd ELSE 0 END) AS py_consol_sm
        FROM all_revenue
        WHERE (finalized_yyyymm >= '{ytd_start}'    AND finalized_yyyymm <= '{report}')
           OR (finalized_yyyymm >= '{ytd_start_py}' AND finalized_yyyymm <= '{report_py}')
        GROUP BY end_cust, oem_re, billto_cust_name_re, channel
        ORDER BY ytd_ext_inv_val DESC
    """)

    con.execute("""
        CREATE OR REPLACE VIEW trend_customer_con AS
        WITH monthly_totals AS (
            SELECT
                finalized_yyyymm,
                MIN(is_finalized)  AS is_finalized,
                SUM(ext_inv_val)   AS month_total
            FROM all_revenue
            GROUP BY finalized_yyyymm
        ),
        customer_monthly AS (
            SELECT
                finalized_yyyymm,
                end_cust,
                oem_re,
                billto_cust_name_re,
                MIN(is_finalized)  AS is_finalized,
                SUM(ext_inv_val)   AS cust_ext_inv_val,
                SUM(consol_sm_usd) AS cust_consol_sm
            FROM all_revenue
            GROUP BY finalized_yyyymm, end_cust, oem_re, billto_cust_name_re
        )
        SELECT
            cm.finalized_yyyymm,
            cm.end_cust,
            cm.oem_re,
            cm.billto_cust_name_re,
            cm.is_finalized,
            cm.cust_ext_inv_val,
            cm.cust_consol_sm,
            mt.month_total                                   AS month_total_ext_inv_val,
            cm.cust_ext_inv_val / NULLIF(mt.month_total, 0) AS revenue_concentration_pct,
            SUM(cm.cust_ext_inv_val / NULLIF(mt.month_total, 0))
                OVER (
                    PARTITION BY cm.finalized_yyyymm
                    ORDER BY cm.cust_ext_inv_val DESC
                )                                            AS cumulative_concentration_pct
        FROM customer_monthly cm
        JOIN monthly_totals mt USING (finalized_yyyymm)
        ORDER BY cm.finalized_yyyymm, cm.cust_ext_inv_val DESC
    """)


def _update_meta(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE OR REPLACE TABLE reporting_db_meta AS
        SELECT
            CURRENT_TIMESTAMP                                          AS built_at,
            (SELECT COUNT(DISTINCT finalized_yyyymm) FROM all_revenue) AS months_loaded,
            (SELECT COUNT(*) FROM all_revenue)                         AS total_revenue_rows,
            (SELECT MAX(finalized_yyyymm) FROM all_revenue)            AS latest_month
    """)
