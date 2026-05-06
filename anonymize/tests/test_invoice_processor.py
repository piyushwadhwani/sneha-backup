"""Tests for InvoiceProcessor end-to-end anonymization."""
from __future__ import annotations

import tempfile
from pathlib import Path

import pandas as pd
import pytest

from anonymize.config import AnonymizationConfig
from anonymize.processors.invoice_processor import InvoiceProcessor
from anonymize.utils.logger import setup_anonymize_logger


def _make_logger():
    import logging
    logger = logging.getLogger("test_invoice")
    logger.setLevel(logging.DEBUG)
    if not logger.handlers:
        logger.addHandler(logging.NullHandler())
    return logger


def _make_sample_df() -> pd.DataFrame:
    return pd.DataFrame({
        "INV_YYYYMM": ["202501", "202501"],
        "Inv Date": ["2025-01-15", "2025-01-20"],
        "EndCust": ["Acme Corp", "Beta Ltd"],
        "Bill To": ["Acme Corp", "Beta Ltd"],
        "Customer Name": ["Acme Corp", "Beta Ltd"],
        "Customer PO": ["PO-001", "PO-002"],
        "Sales Order": ["SO-1001", "SO-1002"],
        "Invoice Number": ["INV-5001", "INV-5002"],
        "ShipTo": ["ACME-US", "BETA-UK"],
        "ShipToCust": ["Acme Corp", "Beta Ltd"],
        "Shipto Country": ["USA", "UK"],
        "ShipTo City": ["New York", "London"],
        "User ID": ["jdoe", "jsmith"],
        "Remarks": ["some internal note", ""],
        "Customer Item": ["CI-001", "CI-002"],
        "Item Number": ["PART-A", "PART-B"],
        "PN_NoHyphen": ["PARTA", "PARTB"],
        "EMT Supplier": ["SupplierX", "SupplierY"],
        "EMT_SUPPLIER2": ["SupplierX", ""],
        "Qty Invoiced": ["100", "200"],
        "Ext Inv Val(USD)": ["5000.00", "8000.00"],
        "Price(USD)": ["50.00", "40.00"],
        "Std Cost(USD)": ["30.00", "25.00"],
        "EXT GM(USD)": ["2000.00", "3000.00"],
        "Ext Inv Val(OriginalCurrency)": ["6750.00", "10800.00"],
        "Price(OriginalCurrency)": ["67.50", "54.00"],
        "Std Cost(OriginalCurrency)": ["40.50", "33.75"],
        "EXT GM(OriginalCurrency)": ["2700.00", "4050.00"],
        "Site": ["US01", "UK01"],
        "Currency(Original)": ["CAD", "GBP"],
    })


class TestInvoiceProcessor:
    def setup_method(self):
        self.config = AnonymizationConfig()
        self.logger = _make_logger()
        self.processor = InvoiceProcessor(self.config, self.logger)

    def test_can_process_invoice_file(self):
        assert self.processor.can_process(Path("invoice_data.csv"))
        assert self.processor.can_process(Path("revenue_2025.xlsx"))
        assert not self.processor.can_process(Path("cost_set.csv"))

    def test_process_success(self, tmp_path):
        source = tmp_path / "invoice_data.csv"
        output = tmp_path / "anonymized_invoice_data.csv"
        _make_sample_df().to_csv(source, index=False, encoding="utf-8")

        result = self.processor.process(source, output)

        assert result.status == "success"
        assert result.rows_processed == 2
        assert output.exists()

    def test_customer_names_replaced(self, tmp_path):
        source = tmp_path / "invoice_data.csv"
        output = tmp_path / "out.csv"
        _make_sample_df().to_csv(source, index=False, encoding="utf-8")

        self.processor.process(source, output)
        out_df = pd.read_csv(output)

        assert "Acme Corp" not in out_df["Customer Name"].values
        assert "Beta Ltd" not in out_df["Customer Name"].values
        assert all(v.startswith("CUSTOMER_") for v in out_df["Customer Name"])

    def test_numeric_values_replaced(self, tmp_path):
        source = tmp_path / "invoice_data.csv"
        output = tmp_path / "out.csv"
        _make_sample_df().to_csv(source, index=False, encoding="utf-8")

        self.processor.process(source, output)
        out_df = pd.read_csv(output)

        assert 5000.00 not in out_df["Ext Inv Val(USD)"].values
        assert 8000.00 not in out_df["Ext Inv Val(USD)"].values

    def test_preserved_columns_unchanged(self, tmp_path):
        source = tmp_path / "invoice_data.csv"
        output = tmp_path / "out.csv"
        src_df = _make_sample_df()
        src_df.to_csv(source, index=False, encoding="utf-8")

        self.processor.process(source, output)
        out_df = pd.read_csv(output, dtype=str)

        assert list(out_df["INV_YYYYMM"]) == ["202501", "202501"]
        assert list(out_df["Site"]) == ["US01", "UK01"]

    def test_column_order_preserved(self, tmp_path):
        source = tmp_path / "invoice_data.csv"
        output = tmp_path / "out.csv"
        src_df = _make_sample_df()
        src_df.to_csv(source, index=False, encoding="utf-8")

        self.processor.process(source, output)
        out_df = pd.read_csv(output)

        assert list(out_df.columns) == list(src_df.columns)

    def test_deterministic_across_runs(self, tmp_path):
        source = tmp_path / "invoice_data.csv"
        out1 = tmp_path / "out1.csv"
        out2 = tmp_path / "out2.csv"
        _make_sample_df().to_csv(source, index=False, encoding="utf-8")

        proc1 = InvoiceProcessor(AnonymizationConfig(), self.logger)
        proc2 = InvoiceProcessor(AnonymizationConfig(), self.logger)
        proc1.process(source, out1)
        proc2.process(source, out2)

        df1 = pd.read_csv(out1)
        df2 = pd.read_csv(out2)
        assert df1.equals(df2)

    def test_empty_file_returns_skipped(self, tmp_path):
        source = tmp_path / "invoice_empty.csv"
        source.write_text("", encoding="utf-8")
        output = tmp_path / "out.csv"

        result = self.processor.process(source, output)
        assert result.status == "skipped"

    def test_original_file_not_modified(self, tmp_path):
        source = tmp_path / "invoice_data.csv"
        output = tmp_path / "out.csv"
        _make_sample_df().to_csv(source, index=False, encoding="utf-8")
        original_content = source.read_bytes()

        self.processor.process(source, output)

        assert source.read_bytes() == original_content

    def test_remarks_cleared(self, tmp_path):
        source = tmp_path / "invoice_data.csv"
        output = tmp_path / "out.csv"
        _make_sample_df().to_csv(source, index=False, encoding="utf-8")

        self.processor.process(source, output)
        out_df = pd.read_csv(output)

        assert all(v == "" for v in out_df["Remarks"].fillna(""))

    def test_missing_columns_warn_not_fail(self, tmp_path):
        # Only a subset of columns present
        df = pd.DataFrame({
            "Sales Order": ["SO-1"],
            "Invoice Number": ["INV-1"],
            "Customer Name": ["Some Corp"],
            "Qty Invoiced": ["50"],
            "Price(USD)": ["10.00"],
        })
        source = tmp_path / "invoice_partial.csv"
        output = tmp_path / "out.csv"
        df.to_csv(source, index=False, encoding="utf-8")

        result = self.processor.process(source, output)
        assert result.status == "success"
        assert any("Missing" in w for w in result.warnings)
