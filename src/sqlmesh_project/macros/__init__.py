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
