from sqlglot import exp
from sqlmesh import macro


@macro()
def prepared_path(evaluator, filename: exp.Literal) -> exp.Literal:
    """Return the full path for a prepared parquet file.

    When run_sqlmesh.py is driving the pipeline it injects PREPARED_DATA_DIR
    (absolute).  For direct CLI use the path is derived from report_month.
    """
    fname = filename.name
    base_dir = evaluator.var("PREPARED_DATA_DIR", None)
    if base_dir:
        return exp.Literal.string(f"{base_dir}/{fname}")
    report_month = str(evaluator.var("report_month", "2026-04"))
    year, month = report_month.split("-")
    return exp.Literal.string(f"../../data/prepared/{year}/{month}/{fname}")
