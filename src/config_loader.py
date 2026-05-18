"""
Backward-compatible config loading shim.

All loading logic now lives in src/config.py. This module delegates to it
and re-exports the symbols that existing code imports from here, so no
call-site changes are needed.

Migration note:
  Old: from src.config_loader import load_settings
  New: from src.config import load_config         # returns typed PipelineConfig
       from src.config import load_config_from_yaml
       config.to_dict()                           # if a raw dict is needed
"""
from __future__ import annotations

from pathlib import Path

# Re-export ConfigError so existing imports continue to work.
from .config import (
    ConfigError,
    load_config,
    load_config_from_yaml,
)


# Preserve the module-level pattern constants that external code may import.
import re
MONTH_PATTERN = re.compile(r"^\d{4}-\d{2}$")
RUN_VERSION_PATTERN = re.compile(r"^v(\d+)$")


def load_settings(
    settings_path: str = "config/settings.xlsx",
    report_month: str | None = None,
) -> dict:
    """
    Load pipeline config from settings.xlsx and return as a plain dict.

    Delegates to src.config.load_config() and calls .to_dict() so all
    existing callers receive the same structure as before, plus two new keys:
      config["transform"]  — fx_rate, excel_data_sheet
      (schema is excluded from the dict; access via PipelineConfig.schema)

    Args:
        settings_path: Path to settings.xlsx.
        report_month: Optional 'YYYY-MM' override. When provided, the Excel
            'Report Month' cell is ignored and all month-scoped paths
            (raw_temp_month_dir, raw_month_dir, snapshot_dir, etc.) are
            re-derived for this month. Pass this whenever the CLI/UI is
            operating on a month other than the one stored in settings.xlsx.

    Prefer load_config() for new code — it returns a typed PipelineConfig.
    """
    cfg = load_config(settings_path, report_month=report_month)

    d = cfg.to_dict()

    # Write the generated YAML mirror alongside settings.xlsx (same as before).
    yaml_path = Path(settings_path).parent / "pipeline.yaml"
    try:
        import yaml
        with yaml_path.open("w", encoding="utf-8") as fh:
            yaml.safe_dump(d, fh, sort_keys=False, allow_unicode=False)
    except Exception:
        pass  # YAML write failure is non-fatal; the dict is what callers use.

    return d


def load_qad_settings(settings_path: str | Path = "config/settings.xlsx") -> dict[str, str]:
    """
    Load global QAD configuration from the qad_settings sheet in settings.xlsx.

    Kept here for backward compatibility. The canonical implementation is in
    src/downloaders/qad/settings.py — both functions read the same sheet.
    """
    path = Path(settings_path)
    if not path.exists():
        return {}
    try:
        from openpyxl import load_workbook
        wb = load_workbook(path, data_only=True)
        if "qad_settings" not in wb.sheetnames:
            return {}
        ws = wb["qad_settings"]
        result: dict[str, str] = {}
        for row in range(2, ws.max_row + 1):
            key = str(ws.cell(row=row, column=1).value or "").strip()
            if not key:
                continue
            result[key] = str(ws.cell(row=row, column=2).value or "").strip()
        return result
    except Exception:
        return {}
