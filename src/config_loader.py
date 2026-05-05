from __future__ import annotations

import re
from pathlib import Path

import yaml
from openpyxl import load_workbook


class ConfigError(Exception):
    pass


MONTH_PATTERN = re.compile(r"^\d{4}-\d{2}$")
RUN_VERSION_PATTERN = re.compile(r"^v(\d+)$")


def _normalize_text(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _require_month(value: str, label: str) -> str:
    if not value:
        raise ConfigError(f"{label} is required in config/settings.xlsx.")
    if not MONTH_PATTERN.fullmatch(value):
        raise ConfigError(f"{label} must use YYYY-MM format in config/settings.xlsx.")

    year, month = value.split("-")
    month_number = int(month)
    if month_number < 1 or month_number > 12:
        raise ConfigError(f"{label} must contain a valid month number in config/settings.xlsx.")
    return f"{year}-{month}"


def _resolve_run_version(run_value: str, output_root: Path, report_month: str) -> int:
    if run_value.lower() != "auto":
        try:
            return int(run_value)
        except ValueError as exc:
            raise ConfigError("Run Version must be 'auto' or a whole number.") from exc

    year, month = report_month.split("-")
    month_root = output_root / year / month
    if not month_root.exists():
        return 1

    versions: list[int] = []
    for child in month_root.iterdir():
        if not child.is_dir():
            continue
        match = RUN_VERSION_PATTERN.fullmatch(child.name)
        if match:
            versions.append(int(match.group(1)))
    return max(versions, default=0) + 1


def _read_key_value_sheet(worksheet, start_row: int = 3) -> dict[str, str]:
    values: dict[str, str] = {}
    for row in range(start_row, worksheet.max_row + 1):
        key = _normalize_text(worksheet.cell(row=row, column=1).value)
        if not key:
            continue
        values[key] = _normalize_text(worksheet.cell(row=row, column=2).value)
    return values


def _parse_threshold(value: str):
    try:
        numeric = float(value)
    except ValueError as exc:
        raise ConfigError("Validation Thresholds must contain numeric values.") from exc
    return int(numeric) if numeric.is_integer() else numeric


def _to_bool(value) -> bool:
    return _normalize_text(value).lower() in {"true", "yes", "1"}


def _to_int_or_none(value):
    text = _normalize_text(value)
    if not text:
        return None
    try:
        return int(float(text))
    except ValueError as exc:
        raise ConfigError(f"Expected an integer value but got '{text}'.") from exc


def _load_download_sources(workbook) -> dict[str, dict[str, object]]:
    defaults: dict[str, dict[str, object]] = {
        "revenue": {
            "source_type": "manual",
            "enabled": False,
            "host": "",
            "port": None,
            "username": "",
            "password_env": "",
            "remote_path": "",
            "filename_pattern": "",
            "timeout_seconds": 120,
            "options": {},
        },
        "order_backlog": {
            "source_type": "manual",
            "enabled": False,
            "host": "",
            "port": None,
            "username": "",
            "password_env": "",
            "remote_path": "",
            "filename_pattern": "",
            "timeout_seconds": 120,
            "options": {},
        },
        "gl_transactions": {
            "source_type": "manual",
            "enabled": False,
            "host": "",
            "port": None,
            "username": "",
            "password_env": "",
            "remote_path": "",
            "filename_pattern": "",
            "timeout_seconds": 120,
            "options": {},
        },
    }

    if "Download Sources" not in workbook.sheetnames:
        return defaults

    worksheet = workbook["Download Sources"]
    grouped: dict[str, dict[str, str]] = {}
    for row in range(2, worksheet.max_row + 1):
        file_key = _normalize_text(worksheet.cell(row=row, column=1).value)
        setting = _normalize_text(worksheet.cell(row=row, column=2).value)
        if not file_key or not setting:
            continue
        grouped.setdefault(file_key, {})[setting] = _normalize_text(
            worksheet.cell(row=row, column=3).value
        )

    _empty_source: dict[str, object] = {
        "source_type": "manual",
        "enabled": False,
        "host": "",
        "port": None,
        "username": "",
        "password_env": "",
        "remote_path": "",
        "filename_pattern": "",
        "timeout_seconds": 120,
        "options": {},
    }

    for file_key, parsed in grouped.items():
        if file_key not in defaults:
            defaults[file_key] = dict(_empty_source)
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
            setting.split(".", 1)[1].strip(): value
            for setting, value in parsed.items()
            if setting.startswith("options.") and setting.split(".", 1)[1].strip()
        }
        # dest_filename / dest_dir are used by extra file keys (e.g. qad_report rows)
        if "dest_filename" in parsed:
            base["dest_filename"] = parsed["dest_filename"]
        if "dest_dir" in parsed:
            base["dest_dir"] = parsed["dest_dir"]

    return defaults


def load_qad_settings(settings_path: str | Path = "config/settings.xlsx") -> dict[str, str]:
    """
    Load global QAD configuration from the qad_settings sheet in settings.xlsx.

    Returns an empty dict if the sheet does not exist or the file is missing.
    Does not affect non-QAD workflows.
    """
    path = Path(settings_path)
    if not path.exists():
        return {}
    workbook = load_workbook(path, data_only=True)
    if "qad_settings" not in workbook.sheetnames:
        return {}
    ws = workbook["qad_settings"]
    result: dict[str, str] = {}
    for row in range(2, ws.max_row + 1):
        key = _normalize_text(ws.cell(row=row, column=1).value)
        if not key:
            continue
        result[key] = _normalize_text(ws.cell(row=row, column=2).value)
    return result


def load_settings(settings_path: str = "config/settings.xlsx") -> dict:
    settings_file = Path(settings_path)
    if not settings_file.exists():
        raise ConfigError("config/settings.xlsx is missing. Run python bootstrap.py first.")

    workbook = load_workbook(settings_file, data_only=True)

    run_settings_sheet = workbook["Run Settings"]
    run_settings = _read_key_value_sheet(run_settings_sheet)
    report_month = _require_month(run_settings.get("Report Month", ""), "Report Month")

    file_locations_sheet = workbook["File Locations"]
    file_locations = _read_key_value_sheet(file_locations_sheet)
    output_root_for_versions = Path(_normalize_text(file_locations.get("Output Folder", "output")) or "output")
    run_version = _resolve_run_version(
        _normalize_text(run_settings.get("Run Version", "auto")) or "auto",
        output_root_for_versions,
        report_month,
    )

    config = {
        "month": report_month,
        "title": _normalize_text(run_settings.get("Report Title", "Monthly Financial Report")),
        "company": _normalize_text(run_settings.get("Company Name", "Acme Corp")),
        "template_version": _normalize_text(run_settings.get("Template Version", "1")),
        "run_version": run_version,
    }

    file_location_map = {
        "Raw Temp Folder": "raw_temp_root",
        "Raw Data Folder": "raw_root",
        "QAD Revenue Filename": "revenue_filename",
        "QAD Backlog Filename": "backlog_filename",
        "QAD GL Filename": "gl_filename",
        "Customer Mapping": "customer_mapping",
        "Account Mapping": "account_mapping",
        "Item Mapping": "item_mapping",
        "Site Mapping": "site_mapping",
        "Output Folder": "output_root",
        "Curated Data Folder": "curated_root",
        "Finalized Data Folder": "finalized_root",
        "YTD Start Month": "ytd_start_month",
    }

    paths: dict[str, str] = {}
    for sheet_key, config_key in file_location_map.items():
        value = _normalize_text(file_locations.get(sheet_key, ""))
        if not value:
            raise ConfigError(f"File Locations -> {sheet_key} cannot be blank in config/settings.xlsx.")
        paths[config_key] = value

    paths["curated_readable_root"] = str(Path("data") / "curated_readable")
    paths["ytd_start_month"] = _require_month(paths["ytd_start_month"], "YTD Start Month")

    year, month = config["month"].split("-")
    raw_temp_root = Path(paths["raw_temp_root"])
    raw_root = Path(paths["raw_root"])
    output_root = Path(paths["output_root"])
    curated_root = Path(paths["curated_root"])
    curated_readable_root = Path(paths["curated_readable_root"])
    finalized_root = Path(paths["finalized_root"])

    paths.update(
        {
            "raw_temp_month_dir": str(raw_temp_root / year / month),
            "raw_month_dir": str(raw_root / year / month),
            "finalized_month_dir": str(finalized_root / year / month),
            "snapshot_dir": str(Path("mappings") / "snapshots" / year / month),
            "curated_version_dir": str(curated_root / year / month / f"v{config['run_version']}"),
            "readable_version_dir": str(curated_readable_root / year / month / f"v{config['run_version']}"),
            "output_version_dir": str(output_root / year / month / f"v{config['run_version']}"),
            "log_path": str(Path("logs") / year / month / f"v{config['run_version']}_run.log"),
            "raw_revenue_path": str(raw_root / year / month / paths["revenue_filename"]),
            "raw_backlog_path": str(raw_root / year / month / paths["backlog_filename"]),
            "raw_gl_path": str(raw_root / year / month / paths["gl_filename"]),
        }
    )
    config["paths"] = paths

    thresholds_sheet = workbook["Validation Thresholds"]
    threshold_rows = _read_key_value_sheet(thresholds_sheet)
    config["thresholds"] = {
        "minimum_revenue_rows": _parse_threshold(threshold_rows.get("Minimum Revenue Rows", "50")),
        "minimum_backlog_rows": _parse_threshold(threshold_rows.get("Minimum Backlog Rows", "10")),
        "minimum_gl_rows": _parse_threshold(threshold_rows.get("Minimum GL Rows", "100")),
        "revenue_delta_warning_pct": _parse_threshold(threshold_rows.get("Revenue Delta Warning %", "0.5")),
    }

    cumulative_sheet = workbook["Cumulative Datasets"]
    cumulative: dict[str, dict[str, object]] = {}
    row = 3
    while True:
        table_name = _normalize_text(cumulative_sheet.cell(row=row, column=1).value)
        if not table_name:
            break
        enabled_value = _normalize_text(cumulative_sheet.cell(row=row, column=2).value).lower()
        ytd_start = _normalize_text(cumulative_sheet.cell(row=row, column=3).value)
        cumulative[table_name] = {
            "enabled": enabled_value == "yes",
            "ytd_start": _require_month(ytd_start, f"Cumulative Datasets -> {table_name} YTD Start Month")
            if enabled_value == "yes"
            else ytd_start,
        }
        row += 1
    config["cumulative"] = cumulative
    config["download_sources"] = _load_download_sources(workbook)

    pipeline_yaml_path = settings_file.parent / "pipeline.yaml"
    with pipeline_yaml_path.open("w", encoding="utf-8") as handle:
        yaml.safe_dump(config, handle, sort_keys=False, allow_unicode=False)

    return config