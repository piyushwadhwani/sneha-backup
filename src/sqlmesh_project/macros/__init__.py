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
