"""
Unified pipeline configuration model.

This module is the single source of truth for all pipeline/report configuration.

EXTERNAL FORMATS (choose one):
  config/settings.xlsx   — Excel workbook (business-friendly, existing default)
  config/settings.yaml   — YAML file (developer-friendly alternative)

CANONICAL INTERNAL MODEL:
  PipelineConfig — typed dataclass; all code should consume this.
  Call load_config() or load_config_from_yaml() to obtain it.
  Call PipelineConfig.to_dict() for backward-compatible dict access.

SCHEMA REGISTRY:
  DEFAULT_SCHEMA centralizes all column definitions for raw datasets and
  mapping files. validate.py imports from here instead of maintaining its
  own parallel copy.

TRANSFORM PARAMETERS:
  TransformConfig holds values that were previously hardcoded in transform.py
  (fx_rate, excel_data_sheet). These are now surfaced in settings.xlsx/yaml.
"""
from __future__ import annotations

import re
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MONTH_PATTERN = re.compile(r"^\d{4}-\d{2}$")
RUN_VERSION_PATTERN = re.compile(r"^v(\d+)$")

# Fields removed during the database-transformation initiative (Phase 1).
# If a settings file still defines them, we log a deprecation warning instead
# of crashing — old config files will be cleaned up later by the user.
_DEPRECATED_FIELDS: frozenset[str] = frozenset({
    "raw_temp_month_dir",
    "prepared_dir",
    "curated_dir",
    "curated_version_dir",
    "transform_db_path",
    "finalized_month_dir",
    "snapshot_dir",
    "run_version",
    # External-format aliases for the same concepts
    "raw_temp_root",
    "raw_temp_folder",
    "curated_root",
    "curated_readable_root",
    "curated_data_folder",
    "curated_readable_folder",
    "finalized_root",
    "finalized_data_folder",
})


def _warn_deprecated(present: set[str], origin: str) -> None:
    """Emit a single deprecation warning for any retired config fields."""
    stale = sorted(present & _DEPRECATED_FIELDS)
    if not stale:
        return
    warnings.warn(
        f"{origin}: the following config fields are deprecated and ignored "
        f"after the database-transformation initiative: {', '.join(stale)}. "
        "Remove them from your settings file; they will be removed entirely "
        "in a future release.",
        DeprecationWarning,
        stacklevel=3,
    )


class ConfigError(Exception):
    pass


# ---------------------------------------------------------------------------
# Transform config — previously hardcoded values in transform.py
# ---------------------------------------------------------------------------

@dataclass
class TransformConfig:
    """Configurable parameters for the DuckDB transform phase."""
    fx_rate: float = 1.35
    excel_data_sheet: str = "Sheet1"


# ---------------------------------------------------------------------------
# Schema registry — single source of truth for input column definitions
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RawDatasetSchema:
    """Schema for one raw input dataset (revenue / backlog / gl)."""
    label: str
    path_key: str
    filename_key: str
    expected_columns: tuple[str, ...]
    null_columns: tuple[str, ...]
    value_checks: tuple[tuple[str, str], ...]       # (column, error_message)
    date_columns: tuple[tuple[str, bool], ...]       # (column, enforce_in_month)
    threshold_keys: tuple[str, ...]
    mapping_columns: tuple[tuple[str, str], ...]    # (data_column, mapping_name)

    def as_raw_spec(self) -> dict[str, Any]:
        """Return the dict representation used by ValidationRunner."""
        return {
            "label": self.label,
            "path_key": self.path_key,
            "filename_key": self.filename_key,
            "expected_columns": list(self.expected_columns),
            "null_columns": list(self.null_columns),
            "value_checks": list(self.value_checks),
            "date_columns": list(self.date_columns),
            "threshold_keys": self.threshold_keys,
            "mapping_columns": dict(self.mapping_columns),
        }


@dataclass(frozen=True)
class MappingSchema:
    """Schema for one mapping file (customer / account / item / site)."""
    filename: str
    code_column: str
    expected_columns: tuple[str, ...]

    def as_mapping_spec(self) -> dict[str, Any]:
        """Return the dict representation used by ValidationRunner."""
        return {
            "filename": self.filename,
            "code_column": self.code_column,
            "expected_columns": list(self.expected_columns),
        }


@dataclass
class SchemaConfig:
    raw_datasets: dict[str, RawDatasetSchema]
    mappings: dict[str, MappingSchema]

    def raw_specs(self) -> dict[str, dict]:
        """Convert all raw dataset schemas to the legacy dict format."""
        return {k: v.as_raw_spec() for k, v in self.raw_datasets.items()}

    def mapping_specs(self) -> dict[str, dict]:
        """Convert all mapping schemas to the legacy dict format."""
        return {k: v.as_mapping_spec() for k, v in self.mappings.items()}


# Central schema — every column name is defined exactly once here.
DEFAULT_SCHEMA = SchemaConfig(
    raw_datasets={
        "revenue": RawDatasetSchema(
            label="revenue.xlsx",
            path_key="raw_revenue_path",
            filename_key="revenue_filename",
            expected_columns=(
                "INV_YYYYMM", "Inv Date", "ORD_YYYYMM", "Ord Date", "EndCust",
                "Bill To", "Customer Name", "Cust Type", "Order Line", "Sales Order",
                "Line", "Customer PO", "Ord_Type", "Invoice Number", "PC", "PG",
                "Item Group", "Item Number", "PN_NoHyphen", "Customer Item",
                "Qty Invoiced", "Ext Inv Val(USD)", "ShipTo", "ShipToCust",
                "Shipto Country", "ShipTo City", "Price(USD)", "Std Cost(USD)",
                "EXT GM(USD)", "Ext Inv Val(OriginalCurrency)", "Price(OriginalCurrency)",
                "Std Cost(OriginalCurrency)", "EXT GM(OriginalCurrency)", "Description",
                "Site", "EMT Supplier", "EMT_SUPPLIER2", "EMT Type", "User ID",
                "Item Added", "Design Group", "Remarks", "Exch Rates", "Domain",
                "Currency(Original)",
            ),
            null_columns=("Inv Date", "Bill To", "Item Number", "Site", "Ext Inv Val(USD)"),
            value_checks=(),
            date_columns=(("Inv Date", True),),
            threshold_keys=("min_revenue_rows", "minimum_revenue_rows"),
            mapping_columns=(
                ("Bill To", "customer_mapping"),
                ("Item Number", "item_mapping"),
                ("Site", "site_mapping"),
            ),
        ),
        "order_backlog": RawDatasetSchema(
            label="order_backlog.xlsx",
            path_key="raw_backlog_path",
            filename_key="backlog_filename",
            expected_columns=(
                "Order Line", "Sales Order", "Line", "Ord_Type", "DUE_YYYYMM",
                "REQ_YYYYMM", "ORD_YYYYMM", "PROM_YYYYMM", "Due Date", "Reqd Date",
                "Ord Date", "PromDate", "EndCust", "PC", "PG", "Item Group",
                "Item Number", "PN_NoHyphen", "Customer Item", "Bill To",
                "Customer Name", "Cust Type", "Backlog Qty", "Ext Backlog Val(USD)",
                "Buyer/Planner", "Purchase Order", "ShipTo", "ShipToCust",
                "ShipTo Cntry", "City", "Price(USD)", "Std Cost(USD)",
                "Ext Margin(USD)", "Ext Backlog Val(OriginalCurrency)",
                "Price(OriginalCurrency)", "Std Cost(OriginalCurrency)",
                "Ext Margin(OriginalCurrency)", "Description", "EMT Supplier",
                "EMT_SUPPLIER2", "EMT Type", "Remarks", "Qty Ordered",
                "Quantity Shipped", "Qty Invoiced", "Entered By", "Category",
                "Exch Rates", "Domain", "Currency(Original)",
            ),
            null_columns=("Ord Date", "Bill To", "Item Number", "Ext Backlog Val(USD)"),
            value_checks=(),
            date_columns=(("Ord Date", True), ("Due Date", False)),
            threshold_keys=("min_backlog_rows", "minimum_backlog_rows"),
            mapping_columns=(
                ("Bill To", "customer_mapping"),
                ("Item Number", "item_mapping"),
                ("ShipTo", "site_mapping"),
            ),
        ),
        "gl": RawDatasetSchema(
            label="gl_transactions.xlsx",
            path_key="raw_gl_path",
            filename_key="gl_filename",
            expected_columns=(
                "date", "account_code", "description", "debit", "credit",
                "reference", "period", "journal_type",
            ),
            null_columns=("date", "account_code", "debit", "credit"),
            value_checks=(
                ("debit", "GL debit values must be non-negative."),
                ("credit", "GL credit values must be non-negative."),
            ),
            date_columns=(("date", True),),
            threshold_keys=("min_gl_rows", "minimum_gl_rows"),
            mapping_columns=(("account_code", "account_mapping"),),
        ),
    },
    mappings={
        "customer_mapping": MappingSchema(
            filename="customer_mapping.xlsx",
            code_column="customer_code",
            expected_columns=("customer_code", "customer_name", "region", "segment"),
        ),
        "account_mapping": MappingSchema(
            filename="account_mapping.xlsx",
            code_column="account_code",
            expected_columns=("account_code", "account_name", "category"),
        ),
        "item_mapping": MappingSchema(
            filename="item_mapping.xlsx",
            code_column="item_code",
            expected_columns=("item_code", "item_name", "product_family"),
        ),
        "site_mapping": MappingSchema(
            filename="site_mapping.xlsx",
            code_column="site_code",
            expected_columns=("site_code", "site_name", "region", "country"),
        ),
    },
)


# ---------------------------------------------------------------------------
# Cumulative table config
# ---------------------------------------------------------------------------

@dataclass
class CumulativeTableConfig:
    enabled: bool
    ytd_start: str  # YYYY-MM


# ---------------------------------------------------------------------------
# Canonical pipeline config
# ---------------------------------------------------------------------------

@dataclass
class PipelineConfig:
    """
    The single canonical internal representation of all pipeline configuration.

    Obtain via load_config() (from Excel) or load_config_from_yaml() (from YAML).
    Call to_dict() for backward-compatible dict access used by existing modules.

    Database-transformation initiative (2026-05): per-month folder layout
    (raw_temp / prepared / curated / curated/vN / finalized / snapshots) has
    been retired in favour of a single DuckDB warehouse at `warehouse_path`.
    The only month-scoped path that survives is `raw_month_dir`, which holds
    the user's per-period raw uploads.
    """
    month: str
    title: str
    company: str
    template_version: str
    paths: dict[str, str]
    thresholds: dict[str, Any]
    cumulative: dict[str, CumulativeTableConfig]
    download_sources: dict[str, dict]
    transform: TransformConfig
    warehouse_path: str = "data/warehouse.duckdb"
    schema: SchemaConfig = field(default_factory=lambda: DEFAULT_SCHEMA)

    def to_dict(self) -> dict[str, Any]:
        """
        Serialize to the legacy flat dict expected by all existing pipeline modules.

        All keys match what config_loader.load_settings() previously returned.
        New keys (transform, schema, warehouse_path) are also included.
        """
        return {
            "month": self.month,
            "title": self.title,
            "company": self.company,
            "template_version": self.template_version,
            "paths": self.paths,
            "thresholds": self.thresholds,
            "cumulative": {
                k: {"enabled": v.enabled, "ytd_start": v.ytd_start}
                for k, v in self.cumulative.items()
            },
            "download_sources": self.download_sources,
            "transform": {
                "fx_rate": self.transform.fx_rate,
                "excel_data_sheet": self.transform.excel_data_sheet,
            },
            "warehouse_path": self.warehouse_path,
        }


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------

def _require_month(value: str, label: str) -> str:
    if not value:
        raise ConfigError(f"{label} is required.")
    if not MONTH_PATTERN.fullmatch(value):
        raise ConfigError(f"{label} must use YYYY-MM format (got '{value}').")
    year, month = value.split("-")
    if not (1 <= int(month) <= 12):
        raise ConfigError(f"{label} has an invalid month number: {month}.")
    return f"{year}-{month}"


def _require_positive_float(value: Any, label: str) -> float:
    try:
        f = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{label} must be a number (got '{value}').") from exc
    if f <= 0:
        raise ConfigError(f"{label} must be positive (got {f}).")
    return f


def validate_config(config: PipelineConfig) -> list[str]:
    """
    Run all validation rules against a PipelineConfig.

    Returns a list of error strings. An empty list means the config is valid.
    Raises ConfigError immediately on structural issues; returns warnings/errors
    for business-rule problems so callers can choose how to handle them.
    """
    errors: list[str] = []

    # Month
    try:
        _require_month(config.month, "month")
    except ConfigError as exc:
        errors.append(str(exc))

    # YTD start consistency
    ytd_start = config.paths.get("ytd_start_month", "")
    if ytd_start:
        try:
            _require_month(ytd_start, "ytd_start_month")
            if ytd_start > config.month:
                errors.append(
                    f"ytd_start_month ({ytd_start}) is after report month ({config.month}). "
                    "YTD calculations would have no prior months."
                )
        except ConfigError as exc:
            errors.append(str(exc))

    # FX rate
    if config.transform.fx_rate <= 0:
        errors.append(f"transform.fx_rate must be positive (got {config.transform.fx_rate}).")

    # Sheet name
    if not config.transform.excel_data_sheet.strip():
        errors.append("transform.excel_data_sheet cannot be blank.")

    # Thresholds
    for key, val in config.thresholds.items():
        if val is not None and (not isinstance(val, (int, float)) or val < 0):
            errors.append(f"thresholds.{key} must be a non-negative number (got {val!r}).")

    # Required paths (only the survivors after database-transformation)
    required_path_keys = [
        "raw_root", "revenue_filename", "backlog_filename", "gl_filename",
    ]
    for key in required_path_keys:
        if not config.paths.get(key, "").strip():
            errors.append(f"paths.{key} is required but missing or blank.")

    # Cumulative consistency
    for table_name, cfg in config.cumulative.items():
        if cfg.enabled and not cfg.ytd_start:
            errors.append(
                f"cumulative.{table_name}.ytd_start is required when enabled=true."
            )
        if cfg.enabled and cfg.ytd_start:
            try:
                _require_month(cfg.ytd_start, f"cumulative.{table_name}.ytd_start")
            except ConfigError as exc:
                errors.append(str(exc))

    return errors


# ---------------------------------------------------------------------------
# Path derivation (single place where month-scoped paths are computed)
# ---------------------------------------------------------------------------

def _derive_paths(
    locations: dict[str, str],
    report_month: str,
) -> dict[str, str]:
    """
    Derive month-scoped paths from root locations.

    Database-transformation initiative: the only surviving month-scoped path
    is `raw_month_dir` (where per-period raw uploads live). `mappings_current_dir`
    is also exposed but is NOT month-scoped. All curated/finalized/snapshot
    folders have been replaced by the single warehouse DB.
    """
    year, month_num = report_month.split("-")
    raw_root = Path(locations["raw_root"])
    output_root = Path(locations.get("output_root", "output"))

    paths: dict[str, str] = dict(locations)
    paths.update(
        {
            "raw_month_dir": str(raw_root / year / month_num),
            "mappings_current_dir": str(Path("mappings") / "current"),
            "output_root": str(output_root),
            "log_path": str(Path("logs") / year / month_num / "run.log"),
            "raw_revenue_path": str(raw_root / year / month_num / locations["revenue_filename"]),
            "raw_backlog_path": str(raw_root / year / month_num / locations["backlog_filename"]),
            "raw_gl_path": str(raw_root / year / month_num / locations["gl_filename"]),
        }
    )
    return paths


# ---------------------------------------------------------------------------
# Excel loader (config/settings.xlsx → PipelineConfig)
# ---------------------------------------------------------------------------

def _normalize(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _read_kv_sheet(ws, start_row: int = 3) -> dict[str, str]:
    result: dict[str, str] = {}
    for row in range(start_row, ws.max_row + 1):
        key = _normalize(ws.cell(row=row, column=1).value)
        if not key:
            continue
        result[key] = _normalize(ws.cell(row=row, column=2).value)
    return result


def _parse_threshold(value: str, label: str) -> int | float:
    try:
        n = float(value)
    except (ValueError, TypeError) as exc:
        raise ConfigError(f"Validation Threshold '{label}' must be numeric (got '{value}').") from exc
    return int(n) if n.is_integer() else n


def _to_bool(value: Any) -> bool:
    return _normalize(value).lower() in {"true", "yes", "1"}


def _to_int_or_none(value: Any) -> int | None:
    text = _normalize(value)
    if not text:
        return None
    try:
        return int(float(text))
    except ValueError as exc:
        raise ConfigError(f"Expected integer, got '{text}'.") from exc


def _load_download_sources_from_wb(workbook) -> dict[str, dict]:
    defaults: dict[str, dict] = {
        "revenue": {"source_type": "manual", "enabled": False, "host": "", "port": None,
                    "username": "", "password_env": "", "remote_path": "",
                    "filename_pattern": "", "timeout_seconds": 120, "options": {}},
        "order_backlog": {"source_type": "manual", "enabled": False, "host": "", "port": None,
                         "username": "", "password_env": "", "remote_path": "",
                         "filename_pattern": "", "timeout_seconds": 120, "options": {}},
        "gl_transactions": {"source_type": "manual", "enabled": False, "host": "", "port": None,
                            "username": "", "password_env": "", "remote_path": "",
                            "filename_pattern": "", "timeout_seconds": 120, "options": {}},
    }

    if "Download Sources" not in workbook.sheetnames:
        return defaults

    ws = workbook["Download Sources"]
    grouped: dict[str, dict[str, str]] = {}
    for row in range(2, ws.max_row + 1):
        file_key = _normalize(ws.cell(row=row, column=1).value)
        setting = _normalize(ws.cell(row=row, column=2).value)
        if not file_key or not setting:
            continue
        grouped.setdefault(file_key, {})[setting] = _normalize(ws.cell(row=row, column=3).value)

    _empty: dict = {
        "source_type": "manual", "enabled": False, "host": "", "port": None,
        "username": "", "password_env": "", "remote_path": "",
        "filename_pattern": "", "timeout_seconds": 120, "options": {},
    }
    for file_key, parsed in grouped.items():
        if file_key not in defaults:
            defaults[file_key] = dict(_empty)
        base = defaults[file_key]
        base["source_type"] = parsed.get("source_type", str(base["source_type"])) or "manual"
        base["enabled"] = _to_bool(parsed.get("enabled", "false"))
        base["host"] = parsed.get("host", "")
        base["port"] = _to_int_or_none(parsed.get("port", ""))
        base["username"] = parsed.get("username", "")
        base["password_env"] = parsed.get("password_env", "")
        base["remote_path"] = parsed.get("remote_path", "")
        base["filename_pattern"] = parsed.get("filename_pattern", "")
        timeout = _to_int_or_none(parsed.get("timeout_seconds", ""))
        base["timeout_seconds"] = timeout if timeout is not None else 120
        base["options"] = {
            s.split(".", 1)[1].strip(): v
            for s, v in parsed.items()
            if s.startswith("options.") and s.split(".", 1)[1].strip()
        }
        if "dest_filename" in parsed:
            base["dest_filename"] = parsed["dest_filename"]
        if "dest_dir" in parsed:
            base["dest_dir"] = parsed["dest_dir"]

    return defaults


def load_config(
    settings_path: str | Path = "config/settings.xlsx",
    report_month: str | None = None,
) -> PipelineConfig:
    """
    Load PipelineConfig from config/settings.xlsx.

    This is the primary loader for the Excel-based config workflow.
    Raises ConfigError on any structural or validation problem.

    Args:
        settings_path: Path to settings.xlsx.
        report_month: Optional 'YYYY-MM' override. When provided, the Excel
            'Report Month' cell is ignored. Lets the UI drive the month without
            requiring an xlsx edit + reload.
    """
    from openpyxl import load_workbook

    path = Path(settings_path)
    if not path.exists():
        raise ConfigError(
            f"{path} is missing. Run python bootstrap.py first."
        )

    wb = load_workbook(path, data_only=True)

    # --- Run Settings ---
    run_raw = _read_kv_sheet(wb["Run Settings"])
    if report_month is not None:
        report_month = _require_month(_normalize(report_month), "report_month")
    else:
        report_month = _require_month(_normalize(run_raw.get("Report Month", "")), "Report Month")
    title = _normalize(run_raw.get("Report Title", "Monthly Financial Report")) or "Monthly Financial Report"
    company = _normalize(run_raw.get("Company Name", "Acme Corp")) or "Acme Corp"
    template_version = _normalize(run_raw.get("Template Version", "1")) or "1"

    # TransformConfig — read from Run Settings if present, else use defaults
    try:
        fx_rate = float(_normalize(run_raw.get("FX Rate (non-reporting)", "1.35")) or "1.35")
    except ValueError:
        fx_rate = 1.35
    excel_data_sheet = _normalize(run_raw.get("Excel Data Sheet", "Sheet1")) or "Sheet1"
    transform_cfg = TransformConfig(fx_rate=fx_rate, excel_data_sheet=excel_data_sheet)

    # --- File Locations ---
    file_loc_raw = _read_kv_sheet(wb["File Locations"])
    # Only the survivors after the database-transformation initiative are required.
    # Removed roots (Raw Temp Folder, Curated Data Folder, Finalized Data Folder)
    # are accepted but ignored with a deprecation warning.
    _required_locations = {
        "Raw Data Folder": "raw_root",
        "QAD Revenue Filename": "revenue_filename",
        "QAD Backlog Filename": "backlog_filename",
        "QAD GL Filename": "gl_filename",
        "Customer Mapping": "customer_mapping",
        "Account Mapping": "account_mapping",
        "Item Mapping": "item_mapping",
        "Site Mapping": "site_mapping",
        "YTD Start Month": "ytd_start_month",
    }
    _optional_locations = {
        "Output Folder": "output_root",
    }
    _deprecated_location_keys = {
        "Raw Temp Folder": "raw_temp_root",
        "Curated Data Folder": "curated_root",
        "Curated Readable Folder": "curated_readable_root",
        "Finalized Data Folder": "finalized_root",
    }
    locations: dict[str, str] = {}
    for sheet_key, cfg_key in _required_locations.items():
        val = _normalize(file_loc_raw.get(sheet_key, ""))
        if not val:
            raise ConfigError(
                f"File Locations → '{sheet_key}' cannot be blank in {path.name}."
            )
        locations[cfg_key] = val
    for sheet_key, cfg_key in _optional_locations.items():
        val = _normalize(file_loc_raw.get(sheet_key, ""))
        if val:
            locations[cfg_key] = val

    # Detect deprecated rows in the sheet so we can warn the user.
    _deprecated_present: set[str] = {
        cfg_key for sheet_key, cfg_key in _deprecated_location_keys.items()
        if _normalize(file_loc_raw.get(sheet_key, ""))
    }
    if _normalize(run_raw.get("Run Version", "")):
        _deprecated_present.add("run_version")
    _warn_deprecated(_deprecated_present, f"{path.name} File Locations")

    ytd_start = _require_month(locations["ytd_start_month"], "YTD Start Month")
    locations["ytd_start_month"] = ytd_start

    paths = _derive_paths(locations, report_month)

    warehouse_path = _normalize(
        file_loc_raw.get("Warehouse Path", "")
    ) or _normalize(run_raw.get("Warehouse Path", "")) or "data/warehouse.duckdb"

    # --- Validation Thresholds ---
    threshold_raw = _read_kv_sheet(wb["Validation Thresholds"])
    thresholds = {
        "minimum_revenue_rows": _parse_threshold(threshold_raw.get("Minimum Revenue Rows", "50"), "Minimum Revenue Rows"),
        "minimum_backlog_rows": _parse_threshold(threshold_raw.get("Minimum Backlog Rows", "10"), "Minimum Backlog Rows"),
        "minimum_gl_rows": _parse_threshold(threshold_raw.get("Minimum GL Rows", "100"), "Minimum GL Rows"),
        "revenue_delta_warning_pct": _parse_threshold(threshold_raw.get("Revenue Delta Warning %", "0.5"), "Revenue Delta Warning %"),
    }

    # --- Cumulative Datasets ---
    cumulative: dict[str, CumulativeTableConfig] = {}
    cum_ws = wb["Cumulative Datasets"]
    row = 3
    while True:
        table_name = _normalize(cum_ws.cell(row=row, column=1).value)
        if not table_name:
            break
        enabled_val = _normalize(cum_ws.cell(row=row, column=2).value).lower()
        ytd_cell = _normalize(cum_ws.cell(row=row, column=3).value)
        enabled = enabled_val == "yes"
        ytd = _require_month(ytd_cell, f"Cumulative → {table_name} YTD Start") if enabled else ytd_cell
        cumulative[table_name] = CumulativeTableConfig(enabled=enabled, ytd_start=ytd)
        row += 1

    download_sources = _load_download_sources_from_wb(wb)

    cfg = PipelineConfig(
        month=report_month,
        title=title,
        company=company,
        template_version=template_version,
        paths=paths,
        thresholds=thresholds,
        cumulative=cumulative,
        download_sources=download_sources,
        transform=transform_cfg,
        warehouse_path=warehouse_path,
        schema=DEFAULT_SCHEMA,
    )

    errors = validate_config(cfg)
    if errors:
        raise ConfigError(
            "Configuration is invalid:\n" + "\n".join(f"  • {e}" for e in errors)
        )

    return cfg


# ---------------------------------------------------------------------------
# YAML loader (config/settings.yaml → PipelineConfig)
# ---------------------------------------------------------------------------

def load_config_from_yaml(
    settings_path: str | Path = "config/settings.yaml",
    report_month: str | None = None,
) -> PipelineConfig:
    """
    Load PipelineConfig from a YAML settings file.

    The YAML file is the developer-friendly external format.
    See config/settings.yaml.example for the full schema.
    Raises ConfigError on any structural or validation problem.

    Args:
        settings_path: Path to settings.yaml.
        report_month: Optional 'YYYY-MM' override. When provided, the YAML
            'run.month' value is ignored.
    """
    import yaml  # soft import — not required if only using Excel

    path = Path(settings_path)
    if not path.exists():
        raise ConfigError(
            f"{path} not found. "
            "Copy config/settings.yaml.example to config/settings.yaml and fill in your values."
        )

    with path.open("r", encoding="utf-8") as fh:
        raw: dict = yaml.safe_load(fh) or {}

    def _section(key: str) -> dict:
        val = raw.get(key)
        if not isinstance(val, dict):
            raise ConfigError(f"config/settings.yaml: missing or invalid '{key}' section.")
        return val

    run_raw = _section("run")
    file_raw = _section("file_locations")
    threshold_raw = _section("validation_thresholds")
    cumulative_raw = raw.get("cumulative_datasets", {})
    transform_raw = raw.get("transform", {})
    download_raw = raw.get("download_sources", {})

    if report_month is not None:
        report_month = _require_month(str(report_month), "report_month")
    else:
        report_month = _require_month(str(run_raw.get("month", "")), "run.month")
    title = str(run_raw.get("title", "Monthly Financial Report"))
    company = str(run_raw.get("company", "Acme Corp"))
    template_version = str(run_raw.get("template_version", "1"))

    try:
        fx_rate = float(transform_raw.get("fx_rate", 1.35))
    except (TypeError, ValueError):
        fx_rate = 1.35
    excel_data_sheet = str(transform_raw.get("excel_data_sheet", "Sheet1"))
    transform_cfg = TransformConfig(fx_rate=fx_rate, excel_data_sheet=excel_data_sheet)

    _required_yaml_loc_map = {
        "raw_data_folder": "raw_root",
        "qad_revenue_filename": "revenue_filename",
        "qad_backlog_filename": "backlog_filename",
        "qad_gl_filename": "gl_filename",
        "customer_mapping": "customer_mapping",
        "account_mapping": "account_mapping",
        "item_mapping": "item_mapping",
        "site_mapping": "site_mapping",
        "ytd_start_month": "ytd_start_month",
    }
    _optional_yaml_loc_map = {
        "output_folder": "output_root",
    }
    _deprecated_yaml_loc_keys = (
        "raw_temp_folder",
        "curated_data_folder",
        "curated_readable_folder",
        "finalized_data_folder",
    )
    locations: dict[str, str] = {}
    for yaml_key, cfg_key in _required_yaml_loc_map.items():
        val = str(file_raw.get(yaml_key, "")).strip()
        if not val:
            raise ConfigError(f"file_locations.{yaml_key} is required in {path.name}.")
        locations[cfg_key] = val
    for yaml_key, cfg_key in _optional_yaml_loc_map.items():
        val = str(file_raw.get(yaml_key, "")).strip()
        if val:
            locations[cfg_key] = val

    _deprecated_present: set[str] = {
        k for k in _deprecated_yaml_loc_keys if str(file_raw.get(k, "")).strip()
    }
    if str(run_raw.get("run_version", "")).strip():
        _deprecated_present.add("run_version")
    _warn_deprecated(_deprecated_present, f"{path.name} file_locations")

    ytd_start = _require_month(locations["ytd_start_month"], "file_locations.ytd_start_month")
    locations["ytd_start_month"] = ytd_start

    paths = _derive_paths(locations, report_month)

    warehouse_path = str(run_raw.get("warehouse_path", "")).strip() \
        or str(file_raw.get("warehouse_path", "")).strip() \
        or "data/warehouse.duckdb"

    thresholds = {
        "minimum_revenue_rows": int(threshold_raw.get("minimum_revenue_rows", 50)),
        "minimum_backlog_rows": int(threshold_raw.get("minimum_backlog_rows", 10)),
        "minimum_gl_rows": int(threshold_raw.get("minimum_gl_rows", 100)),
        "revenue_delta_warning_pct": float(threshold_raw.get("revenue_delta_warning_pct", 0.5)),
    }

    cumulative: dict[str, CumulativeTableConfig] = {}
    for table_name, cum_cfg in (cumulative_raw or {}).items():
        if not isinstance(cum_cfg, dict):
            continue
        enabled = bool(cum_cfg.get("enabled", False))
        ytd = str(cum_cfg.get("ytd_start", "")).strip()
        if enabled:
            ytd = _require_month(ytd, f"cumulative_datasets.{table_name}.ytd_start")
        cumulative[table_name] = CumulativeTableConfig(enabled=enabled, ytd_start=ytd)

    # Normalise download sources from YAML (same structure as Excel output)
    download_sources: dict[str, dict] = {}
    _default_src = {
        "source_type": "manual", "enabled": False, "host": "", "port": None,
        "username": "", "password_env": "", "remote_path": "",
        "filename_pattern": "", "timeout_seconds": 120, "options": {},
    }
    for key, src in (download_raw or {}).items():
        if not isinstance(src, dict):
            continue
        entry = dict(_default_src)
        entry.update({k: v for k, v in src.items() if k in _default_src or k in ("dest_filename", "dest_dir")})
        if "options" not in entry or not isinstance(entry["options"], dict):
            entry["options"] = {}
        download_sources[key] = entry
    # Ensure the three standard keys are always present
    for key in ("revenue", "order_backlog", "gl_transactions"):
        if key not in download_sources:
            download_sources[key] = dict(_default_src)

    cfg = PipelineConfig(
        month=report_month,
        title=title,
        company=company,
        template_version=template_version,
        paths=paths,
        thresholds=thresholds,
        cumulative=cumulative,
        download_sources=download_sources,
        transform=transform_cfg,
        warehouse_path=warehouse_path,
        schema=DEFAULT_SCHEMA,
    )

    errors = validate_config(cfg)
    if errors:
        raise ConfigError(
            f"{path.name} is invalid:\n" + "\n".join(f"  • {e}" for e in errors)
        )

    return cfg


# ---------------------------------------------------------------------------
# Auto-detect loader
# ---------------------------------------------------------------------------

def load_config_auto(
    config_dir: str | Path = "config",
    report_month: str | None = None,
) -> PipelineConfig:
    """
    Load config preferring settings.yaml if present, falling back to settings.xlsx.

    This is useful for developer workflows where a YAML file is checked in.

    Args:
        config_dir: Directory containing settings.yaml or settings.xlsx.
        report_month: Optional 'YYYY-MM' override forwarded to the loader.
    """
    d = Path(config_dir)
    yaml_path = d / "settings.yaml"
    excel_path = d / "settings.xlsx"

    if yaml_path.exists():
        return load_config_from_yaml(yaml_path, report_month=report_month)
    if excel_path.exists():
        return load_config(excel_path, report_month=report_month)
    raise ConfigError(
        f"No config found in {config_dir}/. "
        "Create config/settings.yaml (see settings.yaml.example) "
        "or run python bootstrap.py to create settings.xlsx."
    )


# ---------------------------------------------------------------------------
# Config rendering (for 'config show' CLI command)
# ---------------------------------------------------------------------------

def render_config(cfg: PipelineConfig) -> str:
    """Return a human-readable summary of the resolved config."""
    import yaml

    d = cfg.to_dict()
    # Remove download_sources from display (can be large and sensitive)
    display = {k: v for k, v in d.items() if k not in ("download_sources", "schema")}
    dl_sources = d.get("download_sources", {})
    display["download_sources"] = {
        k: {
            "source_type": v.get("source_type"),
            "enabled": v.get("enabled"),
            "timeout_seconds": v.get("timeout_seconds"),
        }
        for k, v in dl_sources.items()
    }
    lines = [
        "─" * 60,
        f"  Resolved Pipeline Config — {cfg.month}",
        "─" * 60,
        yaml.dump(display, default_flow_style=False, allow_unicode=True).rstrip(),
        "─" * 60,
    ]
    return "\n".join(lines)
