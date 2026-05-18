"""
Tests for src/config.py — the unified pipeline configuration module.

Coverage:
  - DEFAULT_SCHEMA integrity (no duplicate column names across datasets)
  - _derive_paths() — path derivation formula
  - _require_month() — month format validation
  - validate_config() — business-rule validation
  - PipelineConfig.to_dict() — backward-compatible serialization
  - load_config_from_yaml() — YAML loader round-trip
  - TransformConfig defaults
  - Schema interop — raw_specs() and mapping_specs() match legacy format
"""
from __future__ import annotations

import textwrap
from pathlib import Path

import pytest
import yaml

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import (
    CumulativeTableConfig,
    DEFAULT_SCHEMA,
    ConfigError,
    MappingSchema,
    PipelineConfig,
    RawDatasetSchema,
    SchemaConfig,
    TransformConfig,
    _derive_paths,
    _require_month,
    load_config_from_yaml,
    validate_config,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _minimal_locations() -> dict[str, str]:
    return {
        "raw_temp_root": "data/raw_temp",
        "raw_root": "data/raw",
        "revenue_filename": "revenue.xlsx",
        "backlog_filename": "order_backlog.xlsx",
        "gl_filename": "gl_transactions.xlsx",
        "customer_mapping": "mappings/current/customer_mapping.xlsx",
        "account_mapping": "mappings/current/account_mapping.xlsx",
        "item_mapping": "mappings/current/item_mapping.xlsx",
        "site_mapping": "mappings/current/site_mapping.xlsx",
        "output_root": "output",
        "curated_root": "data/curated",
        "finalized_root": "data/finalized",
        "ytd_start_month": "2025-01",
    }


def _minimal_config(**overrides) -> PipelineConfig:
    locs = _minimal_locations()
    paths = _derive_paths(locs, "2026-05", 1)
    defaults = dict(
        month="2026-05",
        title="Test Report",
        company="Test Co",
        template_version="1",
        run_version=1,
        paths=paths,
        thresholds={
            "minimum_revenue_rows": 50,
            "minimum_backlog_rows": 10,
            "minimum_gl_rows": 100,
            "revenue_delta_warning_pct": 0.5,
        },
        cumulative={
            "revenue": CumulativeTableConfig(enabled=True, ytd_start="2025-01"),
            "order_backlog": CumulativeTableConfig(enabled=False, ytd_start=""),
        },
        download_sources={
            "revenue": {"source_type": "manual", "enabled": False, "options": {}},
        },
        transform=TransformConfig(fx_rate=1.35, excel_data_sheet="Sheet1"),
        schema=DEFAULT_SCHEMA,
    )
    defaults.update(overrides)
    return PipelineConfig(**defaults)


# ---------------------------------------------------------------------------
# DEFAULT_SCHEMA integrity
# ---------------------------------------------------------------------------

class TestDefaultSchema:
    def test_all_raw_dataset_keys_present(self):
        assert set(DEFAULT_SCHEMA.raw_datasets.keys()) == {"revenue", "order_backlog", "gl"}

    def test_all_mapping_keys_present(self):
        # The four file-based mappings (customer/item/account/site) were removed
        # in the database-transformation cleanup — DEFAULT_SCHEMA.mappings is now
        # empty. The active SCD-managed dims live in src.load._MAPPING_REGISTRY.
        assert DEFAULT_SCHEMA.mappings == {}

    def test_revenue_expected_columns_not_empty(self):
        schema = DEFAULT_SCHEMA.raw_datasets["revenue"]
        assert len(schema.expected_columns) > 0

    def test_no_duplicate_columns_within_dataset(self):
        for name, schema in DEFAULT_SCHEMA.raw_datasets.items():
            cols = schema.expected_columns
            assert len(cols) == len(set(cols)), f"Duplicate columns in {name}: {cols}"

    def test_null_columns_are_subset_of_expected(self):
        for name, schema in DEFAULT_SCHEMA.raw_datasets.items():
            for col in schema.null_columns:
                assert col in schema.expected_columns, (
                    f"{name}: null_column '{col}' not in expected_columns"
                )

    def test_mapping_columns_reference_known_mappings(self):
        for name, schema in DEFAULT_SCHEMA.raw_datasets.items():
            for col, mapping_name in schema.mapping_columns:
                assert mapping_name in DEFAULT_SCHEMA.mappings, (
                    f"{name}: mapping_column '{col}' references unknown mapping '{mapping_name}'"
                )

    def test_mapping_code_column_in_expected_columns(self):
        for name, schema in DEFAULT_SCHEMA.mappings.items():
            assert schema.code_column in schema.expected_columns, (
                f"{name}: code_column '{schema.code_column}' not in expected_columns"
            )


# ---------------------------------------------------------------------------
# raw_specs() / mapping_specs() — legacy dict compatibility
# ---------------------------------------------------------------------------

class TestSchemaLegacyConversion:
    def test_raw_specs_has_expected_columns_as_list(self):
        specs = DEFAULT_SCHEMA.raw_specs()
        assert isinstance(specs["revenue"]["expected_columns"], list)

    def test_mapping_specs_is_empty_after_cleanup(self):
        # File-based mappings were removed in the database-transformation
        # cleanup; the legacy serializer should now produce an empty dict.
        assert DEFAULT_SCHEMA.mapping_specs() == {}

    def test_as_raw_spec_round_trips(self):
        schema = DEFAULT_SCHEMA.raw_datasets["revenue"]
        spec = schema.as_raw_spec()
        assert spec["label"] == "revenue.xlsx"
        assert spec["path_key"] == "raw_revenue_path"
        # mapping_columns is empty after the database-transformation cleanup.
        assert spec["mapping_columns"] == {}

    # test_as_mapping_spec_round_trips removed: the four file-based mappings
    # it covered (customer/item/account/site) were deleted in the
    # database-transformation cleanup.


# ---------------------------------------------------------------------------
# _require_month
# ---------------------------------------------------------------------------

class TestRequireMonth:
    def test_valid_month(self):
        assert _require_month("2026-05", "test") == "2026-05"

    def test_invalid_format_raises(self):
        with pytest.raises(ConfigError, match="YYYY-MM"):
            _require_month("202605", "test")

    def test_invalid_month_number_raises(self):
        with pytest.raises(ConfigError):
            _require_month("2026-13", "test")

    def test_empty_raises(self):
        with pytest.raises(ConfigError, match="required"):
            _require_month("", "test")

    def test_zero_month_raises(self):
        with pytest.raises(ConfigError):
            _require_month("2026-00", "test")


# ---------------------------------------------------------------------------
# _derive_paths
# ---------------------------------------------------------------------------

class TestDerivePaths:
    def test_raw_month_dir_includes_year_and_month(self):
        paths = _derive_paths(_minimal_locations(), "2026-05", 1)
        assert "2026" in paths["raw_month_dir"]
        assert "05" in paths["raw_month_dir"]

    def test_curated_version_dir_includes_version(self):
        paths = _derive_paths(_minimal_locations(), "2026-05", 3)
        assert "v3" in paths["curated_version_dir"]

    def test_raw_revenue_path_uses_filename(self):
        paths = _derive_paths(_minimal_locations(), "2026-05", 1)
        assert paths["raw_revenue_path"].endswith("revenue.xlsx")

    def test_output_version_dir_separate_from_curated(self):
        paths = _derive_paths(_minimal_locations(), "2026-05", 1)
        assert paths["output_version_dir"] != paths["curated_version_dir"]

    def test_snapshot_dir_under_mappings(self):
        paths = _derive_paths(_minimal_locations(), "2026-05", 1)
        assert "mappings" in paths["snapshot_dir"]

    def test_log_path_includes_version(self):
        paths = _derive_paths(_minimal_locations(), "2026-05", 2)
        assert "v2" in paths["log_path"]


# ---------------------------------------------------------------------------
# validate_config
# ---------------------------------------------------------------------------

class TestValidateConfig:
    def test_valid_config_has_no_errors(self):
        cfg = _minimal_config()
        assert validate_config(cfg) == []

    def test_invalid_fx_rate_reported(self):
        cfg = _minimal_config(transform=TransformConfig(fx_rate=-1.0, excel_data_sheet="Sheet1"))
        errors = validate_config(cfg)
        assert any("fx_rate" in e for e in errors)

    def test_blank_excel_sheet_reported(self):
        cfg = _minimal_config(transform=TransformConfig(fx_rate=1.35, excel_data_sheet=""))
        errors = validate_config(cfg)
        assert any("excel_data_sheet" in e for e in errors)

    def test_ytd_start_after_report_month_reported(self):
        locs = _minimal_locations()
        locs["ytd_start_month"] = "2026-06"
        paths = _derive_paths(locs, "2026-05", 1)
        cfg = _minimal_config(paths=paths)
        errors = validate_config(cfg)
        assert any("ytd_start_month" in e for e in errors)

    def test_cumulative_enabled_without_ytd_start_reported(self):
        cfg = _minimal_config(
            cumulative={
                "revenue": CumulativeTableConfig(enabled=True, ytd_start=""),
            }
        )
        errors = validate_config(cfg)
        assert any("ytd_start" in e for e in errors)

    def test_negative_threshold_reported(self):
        cfg = _minimal_config(
            thresholds={
                "minimum_revenue_rows": -1,
                "minimum_backlog_rows": 10,
                "minimum_gl_rows": 100,
                "revenue_delta_warning_pct": 0.5,
            }
        )
        errors = validate_config(cfg)
        assert any("minimum_revenue_rows" in e for e in errors)

    def test_missing_required_path_reported(self):
        locs = _minimal_locations()
        del locs["raw_root"]
        paths = _derive_paths(locs | {"raw_root": "data/raw"}, "2026-05", 1)
        del paths["raw_root"]
        cfg = _minimal_config(paths=paths)
        errors = validate_config(cfg)
        assert any("raw_root" in e for e in errors)


# ---------------------------------------------------------------------------
# PipelineConfig.to_dict — backward compatibility
# ---------------------------------------------------------------------------

class TestToDict:
    def test_top_level_keys(self):
        cfg = _minimal_config()
        d = cfg.to_dict()
        for key in ("month", "title", "company", "template_version", "run_version",
                    "paths", "thresholds", "cumulative", "download_sources", "transform"):
            assert key in d, f"Missing key: {key}"

    def test_cumulative_serialized_as_dicts(self):
        cfg = _minimal_config()
        d = cfg.to_dict()
        for table_name, val in d["cumulative"].items():
            assert isinstance(val, dict)
            assert "enabled" in val
            assert "ytd_start" in val

    def test_transform_dict_has_fx_rate(self):
        cfg = _minimal_config(transform=TransformConfig(fx_rate=1.5, excel_data_sheet="Data"))
        d = cfg.to_dict()
        assert d["transform"]["fx_rate"] == 1.5
        assert d["transform"]["excel_data_sheet"] == "Data"

    def test_month_preserved(self):
        cfg = _minimal_config(month="2026-03")
        assert cfg.to_dict()["month"] == "2026-03"


# ---------------------------------------------------------------------------
# load_config_from_yaml — round-trip test
# ---------------------------------------------------------------------------

class TestLoadConfigFromYaml:
    def _write_yaml(self, tmp_path: Path, content: str) -> Path:
        p = tmp_path / "settings.yaml"
        p.write_text(textwrap.dedent(content), encoding="utf-8")
        return p

    def test_minimal_valid_yaml(self, tmp_path):
        p = self._write_yaml(tmp_path, """
            run:
              month: "2026-05"
              title: Test
              company: TestCo
              template_version: "1"
              run_version: 1
            file_locations:
              raw_temp_folder: data/raw_temp
              raw_data_folder: data/raw
              qad_revenue_filename: revenue.xlsx
              qad_backlog_filename: order_backlog.xlsx
              qad_gl_filename: gl_transactions.xlsx
              customer_mapping: mappings/current/customer_mapping.xlsx
              account_mapping: mappings/current/account_mapping.xlsx
              item_mapping: mappings/current/item_mapping.xlsx
              site_mapping: mappings/current/site_mapping.xlsx
              output_folder: output
              curated_data_folder: data/curated
              finalized_data_folder: data/finalized
              ytd_start_month: "2025-01"
            validation_thresholds:
              minimum_revenue_rows: 50
              minimum_backlog_rows: 10
              minimum_gl_rows: 100
              revenue_delta_warning_pct: 0.5
            cumulative_datasets:
              revenue:
                enabled: true
                ytd_start: "2025-01"
            transform:
              fx_rate: 1.35
              excel_data_sheet: Sheet1
        """)
        cfg = load_config_from_yaml(p)
        assert cfg.month == "2026-05"
        assert cfg.transform.fx_rate == 1.35
        assert cfg.transform.excel_data_sheet == "Sheet1"
        assert cfg.cumulative["revenue"].enabled is True

    def test_custom_fx_rate_preserved(self, tmp_path):
        p = self._write_yaml(tmp_path, """
            run:
              month: "2026-05"
              title: T
              company: C
              template_version: "1"
              run_version: 1
            file_locations:
              raw_temp_folder: data/raw_temp
              raw_data_folder: data/raw
              qad_revenue_filename: revenue.xlsx
              qad_backlog_filename: order_backlog.xlsx
              qad_gl_filename: gl_transactions.xlsx
              customer_mapping: mappings/current/customer_mapping.xlsx
              account_mapping: mappings/current/account_mapping.xlsx
              item_mapping: mappings/current/item_mapping.xlsx
              site_mapping: mappings/current/site_mapping.xlsx
              output_folder: output
              curated_data_folder: data/curated
              finalized_data_folder: data/finalized
              ytd_start_month: "2025-01"
            validation_thresholds:
              minimum_revenue_rows: 50
              minimum_backlog_rows: 10
              minimum_gl_rows: 100
              revenue_delta_warning_pct: 0.5
            transform:
              fx_rate: 1.25
              excel_data_sheet: Sheet1
        """)
        cfg = load_config_from_yaml(p)
        assert cfg.transform.fx_rate == 1.25

    def test_missing_required_section_raises(self, tmp_path):
        p = self._write_yaml(tmp_path, """
            run:
              month: "2026-05"
        """)
        with pytest.raises(ConfigError, match="file_locations"):
            load_config_from_yaml(p)

    def test_missing_file_raises(self, tmp_path):
        with pytest.raises(ConfigError, match="not found"):
            load_config_from_yaml(tmp_path / "nonexistent.yaml")

    def test_to_dict_round_trip(self, tmp_path):
        p = self._write_yaml(tmp_path, """
            run:
              month: "2026-06"
              title: RT
              company: RTCo
              template_version: "1"
              run_version: 2
            file_locations:
              raw_temp_folder: data/raw_temp
              raw_data_folder: data/raw
              qad_revenue_filename: revenue.xlsx
              qad_backlog_filename: order_backlog.xlsx
              qad_gl_filename: gl_transactions.xlsx
              customer_mapping: mappings/current/customer_mapping.xlsx
              account_mapping: mappings/current/account_mapping.xlsx
              item_mapping: mappings/current/item_mapping.xlsx
              site_mapping: mappings/current/site_mapping.xlsx
              output_folder: output
              curated_data_folder: data/curated
              finalized_data_folder: data/finalized
              ytd_start_month: "2025-01"
            validation_thresholds:
              minimum_revenue_rows: 50
              minimum_backlog_rows: 10
              minimum_gl_rows: 100
              revenue_delta_warning_pct: 0.5
            transform:
              fx_rate: 1.35
              excel_data_sheet: Sheet1
        """)
        cfg = load_config_from_yaml(p)
        d = cfg.to_dict()
        assert d["month"] == "2026-06"
        assert d["run_version"] == 2
        assert d["transform"]["fx_rate"] == 1.35


# ---------------------------------------------------------------------------
# TransformConfig defaults
# ---------------------------------------------------------------------------

class TestTransformConfig:
    def test_default_fx_rate(self):
        t = TransformConfig()
        assert t.fx_rate == 1.35

    def test_default_excel_data_sheet(self):
        t = TransformConfig()
        assert t.excel_data_sheet == "Sheet1"

    def test_custom_values(self):
        t = TransformConfig(fx_rate=2.0, excel_data_sheet="RawData")
        assert t.fx_rate == 2.0
        assert t.excel_data_sheet == "RawData"
