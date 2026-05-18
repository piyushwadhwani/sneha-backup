"""
Report framework — base classes.

Phase 12: Generic report framework for the warehouse-backed pipeline.  Every
report is declared as a subclass of :class:`Report`, registered via the
``@register_report`` decorator from :mod:`src.reports.registry`, and rendered
by :mod:`src.reports.runner`.

CORE PRINCIPLE: SQL does the work.  Every report references a SQLMesh model
under ``src/sqlmesh_project/models/reports/``.  The Python class is thin —
it declares parameters, points at the model, and configures the xlsx schema.
The default :meth:`Report.query` is ``SELECT * FROM <model> WHERE
report_period = <period>``; override only when the report genuinely needs
extra parameter handling.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable


# ---------------------------------------------------------------------------
# Category
# ---------------------------------------------------------------------------

class Category(str, Enum):
    """Top-level grouping shown on the Download Reports page."""
    REVENUE     = "Revenue"
    BACKLOG     = "Backlog"
    GL          = "GL"
    CUSTOMER    = "Customer"
    OPERATIONS  = "Operations"
    OTHER       = "Other"


# ---------------------------------------------------------------------------
# Parameter declaration
# ---------------------------------------------------------------------------

@dataclass
class ReportParam:
    """Declarative parameter for a report.

    Supported `type` values:
      * ``'period'`` — 'YYYY-MM' string.
      * ``'bool'``   — checkbox.
      * ``'int'``    — number input.
      * ``'str'``    — text input.
      * ``'enum'``   — selectbox driven by ``choices``.
    """
    name: str
    type: str = "str"
    required: bool = False
    default: Any = None
    choices: list[str] | None = None
    label: str | None = None
    help: str | None = None

    def display_label(self) -> str:
        return self.label or self.name.replace("_", " ").title()


# ---------------------------------------------------------------------------
# Excel schema
# ---------------------------------------------------------------------------

@dataclass
class ExcelCol:
    """One column in the rendered xlsx.

    Attributes:
        label:        Header text.
        source_col:   Source DataFrame column.
        width:        Excel column width.
        fmt:          openpyxl number_format (e.g. '$#,##0.00', '0.0%', 'YYYY-MM-DD').
        show_if:      Callable(params) -> bool.  When False, column omitted.
        conditional:  Optional dict {'type': 'color_scale', 'min_color': '...', ...}.
    """
    label: str
    source_col: str
    width: int = 12
    fmt: str | None = None
    show_if: Callable[[dict], bool] | None = None
    conditional: dict | None = None


@dataclass
class ExcelSchema:
    """Schema for a single rendered xlsx.

    When ``columns`` is None and ``sheets`` is None, the renderer derives an
    auto-schema from the DataFrame's dtypes.
    """
    columns: list[ExcelCol] | None = None
    sheet_name: str | None = None
    freeze_panes: str | None = "A2"     # default: freeze the header row
    autofilter: bool = True
    # Multi-sheet variant — list of (sheet_name, ExcelSchema)
    sheets: list[tuple[str, "ExcelSchema"]] | None = None


# ---------------------------------------------------------------------------
# Report base
# ---------------------------------------------------------------------------

class Report:
    """Base class for every registered report.

    Subclasses MUST set the class attributes ``id``, ``name``, ``category``,
    and ``sqlmesh_model``.  All fields here are class-level defaults; the
    subclass `Foo(Report)` overrides them by redeclaring the attribute on
    the class body — no decorator gymnastics required.

    The default :meth:`query` is
    ``SELECT * FROM <sqlmesh_model> WHERE <period_param> = <period>``.
    Override when the report needs extra params/joins.

    The default :meth:`format_excel` delegates to
    :func:`src.reports.excel.write_xlsx`.
    """
    id: str = ""
    name: str = ""
    category: Category = Category.OTHER
    description: str = ""
    parameters: list[ReportParam] = []
    sqlmesh_model: str = ""
    excel_schema: ExcelSchema | None = None
    period_param: str = "period"

    # ------------------------------------------------------------------
    # Query — default per-period SELECT
    # ------------------------------------------------------------------
    def query(self, conn, params: dict):
        """Return a polars.DataFrame of report rows.

        Default: ``SELECT * FROM <sqlmesh_model> WHERE
        <period_param_column> = <period>``.  Subclasses override only when
        extra filters / joins / parameters are needed.
        """
        period = params.get(self.period_param)
        if period is None:
            return conn.execute(f"SELECT * FROM {self.sqlmesh_model}").pl()
        return conn.execute(
            f"SELECT * FROM {self.sqlmesh_model} WHERE report_period = ?",
            [period],
        ).pl()

    # ------------------------------------------------------------------
    # Excel formatting — default delegates to excel.write_xlsx
    # ------------------------------------------------------------------
    def format_excel(self, df, params: dict) -> bytes:
        from src.reports.excel import write_xlsx
        return write_xlsx(df, self.excel_schema, params, default_sheet=self.id)

    # ------------------------------------------------------------------
    # Parameter validation
    # ------------------------------------------------------------------
    def validate_params(self, params: dict) -> dict:
        """Return a validated/cleaned copy of params.

        * Required params with no default raise ValueError when missing.
        * Defaults are filled in from ``ReportParam.default``.
        * Enum values are checked against ``choices``.
        """
        out = dict(params or {})
        for p in self.parameters:
            v = out.get(p.name, None)
            if v is None or (isinstance(v, str) and v == ""):
                if p.required and p.default is None:
                    raise ValueError(
                        f"report {self.id!r}: missing required parameter {p.name!r}"
                    )
                out[p.name] = p.default
                continue
            if p.type == "enum" and p.choices and v not in p.choices:
                raise ValueError(
                    f"report {self.id!r}: parameter {p.name!r}={v!r} not in "
                    f"choices {p.choices}"
                )
            if p.type == "int":
                try:
                    out[p.name] = int(v)
                except (TypeError, ValueError) as exc:
                    raise ValueError(
                        f"report {self.id!r}: parameter {p.name!r}={v!r} is not int"
                    ) from exc
            if p.type == "bool":
                out[p.name] = bool(v)
        return out
