"""Tests for CostSetProcessor end-to-end anonymization."""
from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd
import pytest

from anonymize.config import AnonymizationConfig
from anonymize.processors.cost_set_processor import CostSetProcessor


def _make_logger():
    logger = logging.getLogger("test_cost_set")
    logger.setLevel(logging.DEBUG)
    if not logger.handlers:
        logger.addHandler(logging.NullHandler())
    return logger


def _make_sample_df() -> pd.DataFrame:
    return pd.DataFrame({
        "Cost Set": ["CS-2025-01", "CS-2025-01", "CS-2025-02"],
        "Cost Set Type": ["Standard", "Standard", "Standard"],
        "Item": ["PART-A", "PART-B", "PART-C"],
        "Description 1": ["Widget Alpha", "Widget Beta", "Widget Gamma"],
        "Site": ["US01", "US01", "MX01"],
        "Cost Total": ["100.00", "200.00", "150.00"],
        "Cost Update": ["2025-01-01", "2025-01-01", "2025-01-01"],
        "Material TL": ["60.00", "120.00", "90.00"],
        "Labor TL": ["15.00", "30.00", "20.00"],
        "Burden TL": ["10.00", "20.00", "15.00"],
        "Overhead TL": ["10.00", "20.00", "15.00"],
        "Subcontract TL": ["5.00", "10.00", "10.00"],
        "Material LL": ["40.00", "80.00", "60.00"],
        "Labor LL": ["10.00", "20.00", "14.00"],
        "Burden LL": ["7.00", "14.00", "10.00"],
        "Overhead LL": ["7.00", "14.00", "10.00"],
        "Subcontract LL": ["3.00", "7.00", "7.00"],
    })


class TestCostSetProcessor:
    def setup_method(self):
        self.config = AnonymizationConfig()
        self.logger = _make_logger()
        self.processor = CostSetProcessor(self.config, self.logger)

    def test_can_process_cost_file(self):
        assert self.processor.can_process(Path("cost_set_data.csv"))
        assert self.processor.can_process(Path("itemcost_jan.xlsx"))
        assert not self.processor.can_process(Path("invoice_data.csv"))

    def test_process_success(self, tmp_path):
        source = tmp_path / "cost_set.csv"
        output = tmp_path / "anonymized_cost_set.csv"
        _make_sample_df().to_csv(source, index=False, encoding="utf-8")

        result = self.processor.process(source, output)

        assert result.status == "success"
        assert result.rows_processed == 3
        assert output.exists()

    def test_items_anonymized(self, tmp_path):
        source = tmp_path / "cost_set.csv"
        output = tmp_path / "out.csv"
        _make_sample_df().to_csv(source, index=False, encoding="utf-8")

        self.processor.process(source, output)
        out_df = pd.read_csv(output)

        assert "PART-A" not in out_df["Item"].values
        assert all(v.startswith("ITEM_") for v in out_df["Item"])

    def test_cost_set_anonymized(self, tmp_path):
        source = tmp_path / "cost_set.csv"
        output = tmp_path / "out.csv"
        _make_sample_df().to_csv(source, index=False, encoding="utf-8")

        self.processor.process(source, output)
        out_df = pd.read_csv(output)

        assert "CS-2025-01" not in out_df["Cost Set"].values
        assert all(v.startswith("COSTSET_") for v in out_df["Cost Set"])

    def test_cost_set_type_preserved(self, tmp_path):
        source = tmp_path / "cost_set.csv"
        output = tmp_path / "out.csv"
        _make_sample_df().to_csv(source, index=False, encoding="utf-8")

        self.processor.process(source, output)
        out_df = pd.read_csv(output)

        assert list(out_df["Cost Set Type"]) == ["Standard", "Standard", "Standard"]

    def test_cost_update_preserved(self, tmp_path):
        source = tmp_path / "cost_set.csv"
        output = tmp_path / "out.csv"
        _make_sample_df().to_csv(source, index=False, encoding="utf-8")

        self.processor.process(source, output)
        out_df = pd.read_csv(output)

        assert all("2025-01-01" in str(v) for v in out_df["Cost Update"])

    def test_numeric_values_replaced(self, tmp_path):
        source = tmp_path / "cost_set.csv"
        output = tmp_path / "out.csv"
        _make_sample_df().to_csv(source, index=False, encoding="utf-8")

        self.processor.process(source, output)
        out_df = pd.read_csv(output)

        assert 100.00 not in out_df["Cost Total"].values
        assert 200.00 not in out_df["Cost Total"].values

    def test_column_order_preserved(self, tmp_path):
        source = tmp_path / "cost_set.csv"
        output = tmp_path / "out.csv"
        src_df = _make_sample_df()
        src_df.to_csv(source, index=False, encoding="utf-8")

        self.processor.process(source, output)
        out_df = pd.read_csv(output)

        assert list(out_df.columns) == list(src_df.columns)

    def test_original_file_not_modified(self, tmp_path):
        source = tmp_path / "cost_set.csv"
        output = tmp_path / "out.csv"
        _make_sample_df().to_csv(source, index=False, encoding="utf-8")
        original = source.read_bytes()

        self.processor.process(source, output)

        assert source.read_bytes() == original

    def test_empty_file_returns_skipped(self, tmp_path):
        source = tmp_path / "cost_set_empty.csv"
        source.write_text("", encoding="utf-8")
        output = tmp_path / "out.csv"

        result = self.processor.process(source, output)
        assert result.status == "skipped"

    def test_same_cost_set_same_id(self, tmp_path):
        source = tmp_path / "cost_set.csv"
        output = tmp_path / "out.csv"
        _make_sample_df().to_csv(source, index=False, encoding="utf-8")

        self.processor.process(source, output)
        out_df = pd.read_csv(output)

        # First two rows share cost set "CS-2025-01" — should get same fake ID
        assert out_df.at[0, "Cost Set"] == out_df.at[1, "Cost Set"]
        # Third row is different
        assert out_df.at[2, "Cost Set"] != out_df.at[0, "Cost Set"]
