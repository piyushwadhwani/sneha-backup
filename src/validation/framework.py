"""Validation framework — dbt-style "failing rows" SQL pattern.

Each `ValidationCheck` owns one SELECT that returns the failing rows. The
framework wraps it for three jobs:

* `run_check`           — counts failing rows and classifies the check.
* `fetch_failing_rows`  — returns the first N failing rows for in-page drill.
* `export_failing_rows` — writes the full failing set to xlsx for ops triage.

`drillable=False` is for checks where "failing rows" is not a meaningful
concept (e.g. counting empty dim tables). The framework still runs the count.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

import polars as pl


@dataclass(frozen=True)
class ValidationCheck:
    id: str
    label: str
    failing_rows_sql: str
    classify: Callable[[int], str]
    detail_template: str
    params: Callable[[str], list] = field(default_factory=lambda: lambda period: [period])
    drill_columns: list[str] | None = None
    drillable: bool = True


@dataclass
class CheckResult:
    check: ValidationCheck
    count: int
    result: str
    detail: str


def run_check(conn, check: ValidationCheck, period: str) -> CheckResult:
    """Count failing rows and classify the check.

    `failing_rows_sql` is wrapped in `SELECT COUNT(*) FROM (...) t`, so the
    same predicate drives both the summary count and the drill-down list.
    """
    sql = f"SELECT COUNT(*) FROM ({check.failing_rows_sql}) _t"
    n = int(conn.execute(sql, check.params(period)).fetchone()[0] or 0)
    return CheckResult(
        check=check,
        count=n,
        result=check.classify(n),
        detail=check.detail_template.format(n=n),
    )


def fetch_failing_rows(
    conn,
    check: ValidationCheck,
    period: str,
    limit: int = 50,
) -> pl.DataFrame:
    """Return the first `limit` failing rows for the in-page drill.

    For drillable=False checks returns an empty DataFrame.
    """
    if not check.drillable:
        return pl.DataFrame()
    sql = f"{check.failing_rows_sql} LIMIT {int(limit)}"
    df = conn.execute(sql, check.params(period)).pl()
    if check.drill_columns:
        keep = [c for c in check.drill_columns if c in df.columns]
        if keep:
            df = df.select(keep)
    return df


def export_failing_rows(
    conn,
    check: ValidationCheck,
    period: str,
    out_dir: Path,
) -> Path:
    """Write the full failing-rows set to xlsx and return the path.

    Path convention: `<out_dir>/<period>__<check_id>__<YYYYmmddHHMMSS>.xlsx`.
    The timestamp suffix lets ops triage keep multiple snapshots per period
    without overwriting.
    """
    if not check.drillable:
        raise ValueError(f"check {check.id!r} is not drillable")

    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    out_path = out_dir / f"{period}__{check.id}__{stamp}.xlsx"

    df = conn.execute(check.failing_rows_sql, check.params(period)).pl()
    if check.drill_columns:
        keep = [c for c in check.drill_columns if c in df.columns]
        if keep:
            df = df.select(keep)
    df.write_excel(out_path)
    return out_path
