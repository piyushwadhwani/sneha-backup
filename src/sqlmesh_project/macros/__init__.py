from pathlib import Path

import sqlglot
from sqlglot import exp
from sqlmesh import macro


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

    Returns a zero-row SELECT (WHERE 1=0 against mart_sqldb) when no finalized
    parquets exist yet — safe for first-month-of-year runs.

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
        path = Path(finalized_root) / f"{y:04d}" / f"{m:02d}" / "mart_sqldb.parquet"
        if path.is_file():
            prior_paths.append(str(path.resolve()).replace("\\", "/"))
        m += 1
        if m > 12:
            m, y = 1, y + 1

    if not prior_paths:
        # No prior finalized months yet — contribute zero rows to the UNION ALL
        return sqlglot.parse_one(
            "SELECT * FROM reporting_automation.mart_sqldb WHERE 1=0",
            dialect="duckdb",
        )

    paths_sql = "[" + ", ".join(f"'{p}'" for p in prior_paths) + "]"
    return sqlglot.parse_one(
        f"SELECT * FROM read_parquet({paths_sql})",
        dialect="duckdb",
    )
