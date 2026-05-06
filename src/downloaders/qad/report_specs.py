"""
Report-type specifications for QAD browse downloads.

Each QADReportSpec captures everything that differs between report types:
  - which QAD URL to use
  - which page element confirms the page is loaded
  - which domains to run against (and their filename prefixes)
  - which filters to apply (with optional {report_month} placeholder)
  - whether to clear existing filters first
  - whether to export as Excel

Built-in specs are provided for:
  revenue | backlog | gl_transaction

Adding a new report type is as simple as defining a new QADReportSpec
and inserting it into _BUILT_IN_SPECS.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

from src.download_contracts import DownloadConfig
from src.downloaders.qad.exceptions import QADFileDownloadError
from src.downloaders.qad.filters import QADFilter

LOGGER = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class QADReportDomain:
    """Maps a QAD domain name to its output filename prefix."""

    domain: str
    filename_prefix: str


@dataclass
class QADReportSpec:
    """Full specification for one QAD browse report type."""

    report_type: str
    url_option_key: str           # key in qad_settings that holds the report URL
    page_anchor_selector: str     # CSS selector that confirms the page has loaded
    domains: list[QADReportDomain]
    filters: list[QADFilter]
    clear_filters: bool = False   # True → click 'Clear All' before applying filters
    excel_export: bool = True     # True → select Excel (.xlsx) in the export dialog


# ---------------------------------------------------------------------------
# Built-in report specs
# ---------------------------------------------------------------------------

_REVENUE_SPEC = QADReportSpec(
    report_type="revenue",
    url_option_key="revenue_url",
    page_anchor_selector="#tbQuickSearch_BrowseDataGrid",
    domains=[
        QADReportDomain("HSIOCFC, 7177",   "HSIOCFC_REVENUE"),
        QADReportDomain("HSIOCHN, 7045",   "HSIOCHN_REVENUE"),
        QADReportDomain("HSIOIN, BU7136",  "HSIOIN_REVENUE"),
        QADReportDomain("HSIOVTNM, U7199", "HSIOVTNM_REVENUE"),
    ],
    filters=[
        QADFilter(
            field_name="INV_YYYYMM",
            operator="equals",
            value1="{report_month}",
        ),
    ],
)

_BACKLOG_SPEC = QADReportSpec(
    report_type="backlog",
    url_option_key="backlog_url",
    page_anchor_selector="#tbQuickSearch_BrowseDataGrid",
    domains=[
        QADReportDomain("HSIOUSA, 6011", "HSIOUSA_BACKLOG"),
        QADReportDomain("HSIOCAN, 6978", "HSIOCAN_BACKLOG"),
    ],
    filters=[
        QADFilter(
            field_name="Ext Backlog Val(USD)",
            operator="does not equal",
            value1="0",
            numeric=True,
        ),
    ],
)

_GL_TRANSACTION_SPEC = QADReportSpec(
    report_type="gl_transaction",
    url_option_key="gl_transaction_url",
    page_anchor_selector="#browseAdvanceSearchPopup",
    domains=[
        QADReportDomain("HSIOUSA, 6011", "HSIOUSA_GL_TRANSACTIONS"),
        QADReportDomain("HSIOCAN, 6978", "HSIOCAN_GL_TRANSACTIONS"),
    ],
    clear_filters=True,
    filters=[
        QADFilter(
            field_name="GL Cal Yr/GL Pd",
            operator="range",
            value1="{report_month}",
            value2="{report_month}",
            numeric=True,
        ),
    ],
    excel_export=True,
)


_ITEM_COST_SPEC = QADReportSpec(
    report_type="item_cost",
    url_option_key="item_cost_url",
    page_anchor_selector="#browseAdvanceSearchPopup",
    domains=[
        # QADReportDomain("HSIOUSA, 6011", "HSIOUSA_GL_TRANSACTIONS"),
        # QADReportDomain("HSIOCAN, 6978", "HSIOCAN_GL_TRANSACTIONS"),
    ],
    clear_filters=True,
    filters=[
        # QADFilter(
        #     field_name="Cost Set",
        #     operator="range",
        #     value1="{report_month}",
        #     value2="{report_month}",
        #     numeric=True,
        # ),
    ],
    excel_export=True,
)


_BUILT_IN_SPECS: dict[str, QADReportSpec] = {
    "revenue":        _REVENUE_SPEC,
    "backlog":        _BACKLOG_SPEC,
    "gl_transaction": _GL_TRANSACTION_SPEC,
    "item_cost": _ITEM_COST_SPEC
}


# ---------------------------------------------------------------------------
# Spec resolver
# ---------------------------------------------------------------------------

def resolve_report_spec(
    config: DownloadConfig,
    month: Optional[str] = None,
) -> QADReportSpec:
    """
    Return a QADReportSpec for the report type declared in *config.options*.

    Resolution:
      1. Look up the built-in spec by ``options.report_type``.
      2. Apply lightweight overrides from *config.options*
         (url_option_key, page_anchor_selector, clear_filters, excel_export).
      3. Substitute ``{report_month}`` in all filter value fields with *month*
         (stripped to YYYYMM format, dashes removed).

    Raises QADFileDownloadError for unknown report types or a missing
    ``report_type`` option.
    """
    options = dict(config.options or {})
    report_type = options.get("report_type", "").strip()
    if not report_type:
        raise QADFileDownloadError(
            "options.report_type is required (revenue | backlog | gl_transaction| item_cost)."
        )

    base = _BUILT_IN_SPECS.get(report_type)
    if base is None:
        raise QADFileDownloadError(
            f"Unknown report_type '{report_type}'. "
            f"Known types: {', '.join(_BUILT_IN_SPECS)}."
        )

    # Lightweight per-config overrides.
    url_option_key = options.get("url_option_key", base.url_option_key)
    page_anchor = options.get("page_anchor_selector", base.page_anchor_selector)
    clear_filters = _parse_bool(options.get("clear_filters"), base.clear_filters)
    excel_export = _parse_bool(options.get("excel_export"), base.excel_export)

    # Filters: use options.filters (JSON from settings.xlsx) when present,
    # falling back to the built-in spec filters.  This allows per-row filter
    # configuration without touching Python code.
    raw_filters_json = options.get("filters", "").strip()
    if raw_filters_json:
        source_filters = _parse_filters_json(raw_filters_json)
    else:
        source_filters = base.filters

    # Substitute {report_month} placeholder in all filter values.
    yyyymm = (month or "").replace("-", "")[:6]
    resolved_filters = [
        QADFilter(
            field_name=f.field_name,
            operator=f.operator,
            value1=f.value1.replace("{report_month}", yyyymm) if yyyymm else f.value1,
            value2=f.value2.replace("{report_month}", yyyymm) if yyyymm else f.value2,
            numeric=f.numeric,
        )
        for f in source_filters
    ]

    return QADReportSpec(
        report_type=report_type,
        url_option_key=url_option_key,
        page_anchor_selector=page_anchor,
        domains=base.domains,
        filters=resolved_filters,
        clear_filters=clear_filters,
        excel_export=excel_export,
    )


def _parse_filters_json(raw: str) -> list[QADFilter]:
    """
    Parse a JSON filter array from settings.xlsx into QADFilter objects.

    Expected format (value of options.filters in Download Sources sheet):
      [{"field_name": "Cost Set", "operator": "equals", "value1": "STD",
        "value2": "", "numeric": false}]

    Unknown keys are ignored. Missing keys fall back to QADFilter defaults.
    Raises QADFileDownloadError if the JSON is malformed.
    """
    import json

    try:
        items = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise QADFileDownloadError(
            f"options.filters is not valid JSON: {exc}\nValue: {raw!r}"
        ) from exc

    if not isinstance(items, list):
        raise QADFileDownloadError(
            "options.filters must be a JSON array, e.g. [{...}, {...}]"
        )

    filters: list[QADFilter] = []
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            raise QADFileDownloadError(
                f"options.filters[{i}] must be an object with field_name, operator, etc."
            )
        field_name = str(item.get("field_name", "")).strip()
        if not field_name:
            raise QADFileDownloadError(
                f"options.filters[{i}] is missing 'field_name'."
            )
        filters.append(
            QADFilter(
                field_name=field_name,
                operator=str(item.get("operator", "equals")).strip(),
                value1=str(item.get("value1", "")).strip(),
                value2=str(item.get("value2", "")).strip(),
                numeric=bool(item.get("numeric", False)),
            )
        )
    return filters


def _parse_bool(value: Optional[str], default: bool) -> bool:
    if value is None:
        return default
    return str(value).strip().lower() in {"true", "1", "yes", "y"}
