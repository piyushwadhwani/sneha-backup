from pathlib import Path

import sqlglot
from sqlglot import exp
from sqlmesh import macro

# Empty-shape SELECT used when the mis-ship ledger CSV is absent. Keeps the
# stg_misship_ledger model materialisable on fresh repos before any entries
# have been added. Column types must match the populated SELECT below.
_EMPTY_LEDGER_SQL = """
SELECT
  CAST(NULL AS VARCHAR) AS invoice_number,
  CAST(NULL AS VARCHAR) AS domain,
  CAST(NULL AS INTEGER) AS original_inv_yyyymm,
  CAST(NULL AS INTEGER) AS effective_inv_yyyymm
WHERE 1=0
"""


@macro()
def prepared_path(evaluator, filename: exp.Literal) -> exp.Literal:
    fname = filename.name
    base_dir = evaluator.var("PREPARED_DATA_DIR", None)
    if base_dir:
        return exp.Literal.string(base_dir + "/" + fname)
    report_month = str(evaluator.var("report_month", "2026-04"))
    year, month = report_month.split("-")
    return exp.Literal.string("../../data/prepared/" + year + "/" + month + "/" + fname)


@macro()
def report_yyyymm(evaluator) -> exp.Literal:
    """Return the report_month variable as an integer YYYYMM (e.g. 202604)."""
    report_month = str(evaluator.var("report_month", "2026-04"))
    year, month = report_month.split("-")
    return exp.Literal.number(int(year) * 100 + int(month))


@macro()
def prior_yyyymm(evaluator, n: exp.Literal) -> exp.Literal:
    """Return the YYYYMM integer for N months before the report_month variable.

    Handles year boundaries correctly (e.g. 202601 - 1 month → 202512).
    n must be a positive integer literal (1 = prior month, 2 = two months ago, etc.).
    """
    report_month = str(evaluator.var("report_month", "2026-04"))
    year, month = int(report_month.split("-")[0]), int(report_month.split("-")[1])
    offset = int(n.name)
    # Subtract offset months
    total_months = year * 12 + (month - 1) - offset
    result_year = total_months // 12
    result_month = total_months % 12 + 1
    return exp.Literal.number(result_year * 100 + result_month)


@macro()
def ytd_start_yyyymm(evaluator) -> exp.Literal:
    """Return the YTD_START_YYYYMM variable as an integer literal (e.g. 202601).

    Defaults to January of the report_month year if not set.
    """
    val = evaluator.var("YTD_START_YYYYMM", None)
    if val is not None:
        return exp.Literal.number(int(str(val)))
    # Default: January of the reporting year
    report_month = str(evaluator.var("report_month", "2026-04"))
    year = int(report_month.split("-")[0])
    return exp.Literal.number(year * 100 + 1)


@macro()
def ytd_prior_months_union(evaluator) -> exp.Expression:
    """Return a SELECT reading finalized mart_sqldb.parquet files for all prior
    months in the YTD range (ytd_start up to but not including report_month).

    Used as the UNION ALL branch in curated_revenue_monthly so that prior months
    accumulate without duplicating the current month (which comes from mart_sqldb).

    Returns a zero-row SELECT (WHERE 1=0 against mart_sqldb_original) when no
    finalized parquets exist yet — safe for first-month-of-year runs.

    Required SQLMesh variables: FINALIZED_ROOT, YTD_START_YYYYMM (or defaults apply)
    """
    finalized_root = str(evaluator.var("FINALIZED_ROOT", "data/finalized"))

    ytd_start_val = evaluator.var("YTD_START_YYYYMM", None)
    if ytd_start_val is not None:
        ytd_start_yyyymm = int(str(ytd_start_val))
    else:
        report_month_str = str(evaluator.var("report_month", "2026-04"))
        ytd_start_yyyymm = int(report_month_str.split("-")[0]) * 100 + 1

    report_month_str = str(evaluator.var("report_month", "2026-04"))
    year_int = int(report_month_str.split("-")[0])
    month_int = int(report_month_str.split("-")[1])
    report_yyyymm = year_int * 100 + month_int

    sy = ytd_start_yyyymm // 100
    sm = ytd_start_yyyymm % 100

    prior_paths: list[str] = []
    y, m = sy, sm
    while (y * 100 + m) < report_yyyymm:
        # Prefer the new raw filename (mart_sqldb_original.parquet) introduced
        # with the mis-ship deferral system; fall back to the legacy filename
        # for finalized months produced before the rename.  Both contain the
        # same raw shape (no mis-ship columns) — the ledger is applied later
        # in curated_revenue_monthly.
        month_dir = Path(finalized_root) / f"{y:04d}" / f"{m:02d}"
        new_path = month_dir / "mart_sqldb_original.parquet"
        old_path = month_dir / "mart_sqldb.parquet"
        chosen = new_path if new_path.is_file() else (old_path if old_path.is_file() else None)
        if chosen is not None:
            prior_paths.append(str(chosen.resolve()).replace("\\", "/"))
        m += 1
        if m > 12:
            m, y = 1, y + 1

    if not prior_paths:
        # No prior finalized months yet — contribute zero rows to the UNION ALL.
        # Must match the LHS shape in curated_revenue_monthly, which is
        # mart_sqldb_original (raw, no mis-ship columns). mart_sqldb adds
        # original_inv_yyyymm + misship_flag and would break column counts.
        return sqlglot.parse_one(
            "SELECT * FROM reporting_automation.mart_sqldb_original WHERE 1=0",
            dialect="duckdb",
        )

    paths_sql = "[" + ", ".join(f"'{p}'" for p in prior_paths) + "]"
    return sqlglot.parse_one(
        f"SELECT * FROM read_parquet({paths_sql})",
        dialect="duckdb",
    )


@macro()
def misship_ledger_select(evaluator) -> exp.Expression:
    """Return the SELECT body for stg_misship_ledger.

    Reads the mis-ship ledger parquet at MISSHIP_LEDGER_PATH (default:
    data/curated/misship_ledger.parquet).  Returns a zero-row, correctly-shaped
    SELECT when the file is missing so the model is still materialisable on a
    fresh repository with no ledger entries yet.

    The parquet is built by src/ui/services/misship_service.build_master_ledger()
    by appending all promoted monthly raws under data/raw/YYYY/MM/misship.xlsx
    with latest-month-wins dedupe on (invoice_number, domain).

    Parquet columns (written by misship_service):
      invoice_number, domain, original_inv_yyyymm, effective_inv_yyyymm,
      reason, notes, source_month_yyyymm
    Where original_inv_yyyymm / effective_inv_yyyymm are 'YYYY-MM' strings.
    The macro normalises invoice_number / domain (UPPER+TRIM) and strips the
    dash from the month columns so they line up with mart_sqldb.inv_yyyymm
    (VARCHAR 'YYYYMM').  There is no status concept — every uploaded row is
    treated as active; corrections happen by re-uploading the source month.
    """
    ledger_path_var = evaluator.var("MISSHIP_LEDGER_PATH", None)
    if ledger_path_var:
        ledger_path = Path(str(ledger_path_var))
    else:
        ledger_path = Path("data") / "curated" / "misship_ledger.parquet"

    if not ledger_path.is_file():
        return sqlglot.parse_one(_EMPTY_LEDGER_SQL, dialect="duckdb")

    resolved = str(ledger_path.resolve()).replace("\\", "/")
    # The month columns are emitted as INTEGER (e.g. 202604, 202605) to match
    # the type produced by staging revenue models (TRY_CAST(... AS INTEGER))
    # and the finalized prior-month parquets. Without this cast, the COALESCE
    # in mart_sqldb / curated_revenue_monthly raises a Binder error:
    # "Cannot mix values of type VARCHAR and INTEGER in COALESCE".
    sql = f"""
    SELECT
      UPPER(TRIM(CAST(invoice_number AS VARCHAR))) AS invoice_number,
      NULLIF(UPPER(TRIM(CAST(domain AS VARCHAR))), '') AS domain,
      TRY_CAST(REPLACE(CAST(original_inv_yyyymm  AS VARCHAR), '-', '') AS INTEGER) AS original_inv_yyyymm,
      TRY_CAST(REPLACE(CAST(effective_inv_yyyymm AS VARCHAR), '-', '') AS INTEGER) AS effective_inv_yyyymm
    FROM read_parquet('{resolved}')
    WHERE NULLIF(TRIM(CAST(invoice_number AS VARCHAR)), '') IS NOT NULL
    """
    return sqlglot.parse_one(sql, dialect="duckdb")
