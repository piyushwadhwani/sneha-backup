"""Tests for anonymize.strategies — text masking and numeric synthesis."""
from __future__ import annotations

import pytest

from anonymize.config import MaskingConfig, NumericConfig
from anonymize.strategies.numeric_synth import (
    CostSetNumericSynthesizer,
    InvoiceNumericSynthesizer,
)
from anonymize.strategies.text_masking import TextMaskingStrategy


# ---------------------------------------------------------------------------
# TextMaskingStrategy
# ---------------------------------------------------------------------------

class TestTextMaskingStrategy:
    def setup_method(self):
        self.masker = TextMaskingStrategy(MaskingConfig())

    def test_customer_deterministic(self):
        a = self.masker.mask_customer("Acme Corp")
        b = self.masker.mask_customer("Acme Corp")
        assert a == b

    def test_customer_format(self):
        result = self.masker.mask_customer("SomeCustomer")
        assert result.startswith("CUSTOMER_")
        assert result == "CUSTOMER_0001"

    def test_different_customers_get_different_ids(self):
        a = self.masker.mask_customer("Alpha Inc")
        b = self.masker.mask_customer("Beta Ltd")
        assert a != b

    def test_sequential_ids(self):
        masker = TextMaskingStrategy(MaskingConfig())
        first = masker.mask_customer("A")
        second = masker.mask_customer("B")
        assert first == "CUSTOMER_0001"
        assert second == "CUSTOMER_0002"

    def test_user_format(self):
        result = self.masker.mask_user("jdoe")
        assert result.startswith("USER_")

    def test_invoice_format(self):
        result = self.masker.mask_invoice("INV-123456")
        assert result.startswith("INV_")
        assert len(result) == len("INV_000001")

    def test_order_format(self):
        result = self.masker.mask_order("SO-9999")
        assert result.startswith("SO_")

    def test_item_format(self):
        result = self.masker.mask_item("PART-001")
        assert result.startswith("ITEM_")

    def test_location_format(self):
        result = self.masker.mask_location("New York")
        assert result.startswith("LOC_")

    def test_empty_value_returns_empty(self):
        assert self.masker.mask_customer("") == ""
        assert self.masker.mask_customer("nan") == ""
        assert self.masker.mask_customer("none") == ""

    def test_cross_category_isolation(self):
        # Same raw value in two categories must get different fake IDs
        c = self.masker.mask_customer("X")
        u = self.masker.mask_user("X")
        assert c != u

    def test_generic_mask(self):
        result = self.masker.mask_generic("foo", "mycat", "PRE", 3)
        assert result == "PRE_001"


# ---------------------------------------------------------------------------
# InvoiceNumericSynthesizer
# ---------------------------------------------------------------------------

class TestInvoiceNumericSynthesizer:
    def setup_method(self):
        self.synth = InvoiceNumericSynthesizer(NumericConfig())

    def _row(self, seed="seed_abc", negative=False):
        return self.synth.synthesize_row(seed, is_negative=negative)

    def test_deterministic(self):
        a = self._row("seed1")
        b = self._row("seed1")
        assert a == b

    def test_different_seeds_differ(self):
        a = self._row("seed1")
        b = self._row("seed2")
        assert a != b

    def test_ext_inv_val_equals_qty_times_price(self):
        row = self._row()
        qty = row["Qty Invoiced"]
        price = row["Price(USD)"]
        expected = round(qty * price, 2)
        assert abs(row["Ext Inv Val(USD)"] - expected) < 0.01

    def test_ext_gm_equals_ext_inv_minus_cost_total(self):
        row = self._row()
        qty = row["Qty Invoiced"]
        ext_inv = row["Ext Inv Val(USD)"]
        std_cost = row["Std Cost(USD)"]
        expected_gm = round(ext_inv - qty * std_cost, 2)
        assert abs(row["EXT GM(USD)"] - expected_gm) < 0.01

    def test_original_currency_consistent(self):
        row = self._row()
        qty = row["Qty Invoiced"]
        price_orig = row["Price(OriginalCurrency)"]
        expected_ext_orig = round(qty * price_orig, 2)
        assert abs(row["Ext Inv Val(OriginalCurrency)"] - expected_ext_orig) < 0.01

    def test_negative_row(self):
        row = self._row(negative=True)
        assert row["Qty Invoiced"] < 0
        assert row["Ext Inv Val(USD)"] < 0
        assert row["Price(USD)"] < 0

    def test_positive_row_by_default(self):
        row = self._row()
        assert row["Qty Invoiced"] > 0
        assert row["Price(USD)"] > 0

    def test_all_keys_present(self):
        row = self._row()
        expected_keys = {
            "Qty Invoiced", "Price(USD)", "Ext Inv Val(USD)",
            "Std Cost(USD)", "EXT GM(USD)",
            "Price(OriginalCurrency)", "Ext Inv Val(OriginalCurrency)",
            "Std Cost(OriginalCurrency)", "EXT GM(OriginalCurrency)",
        }
        assert expected_keys.issubset(row.keys())


# ---------------------------------------------------------------------------
# CostSetNumericSynthesizer
# ---------------------------------------------------------------------------

class TestCostSetNumericSynthesizer:
    def setup_method(self):
        self.synth = CostSetNumericSynthesizer(NumericConfig())

    def test_deterministic(self):
        a = self.synth.synthesize_row("key1")
        b = self.synth.synthesize_row("key1")
        assert a == b

    def test_cost_total_equals_sum_of_tl(self):
        row = self.synth.synthesize_row("key_sum_check")
        tl_sum = round(
            row["Material TL"] + row["Labor TL"] + row["Burden TL"]
            + row["Overhead TL"] + row["Subcontract TL"],
            2,
        )
        assert abs(row["Cost Total"] - tl_sum) < 0.01

    def test_ll_less_than_or_equal_tl(self):
        row = self.synth.synthesize_row("key_ll_check")
        assert row["Material LL"] <= row["Material TL"]
        assert row["Labor LL"] <= row["Labor TL"]

    def test_all_keys_present(self):
        row = self.synth.synthesize_row("any")
        expected = {
            "Cost Total", "Material TL", "Labor TL", "Burden TL",
            "Overhead TL", "Subcontract TL",
            "Material LL", "Labor LL", "Burden LL",
            "Overhead LL", "Subcontract LL",
        }
        assert expected.issubset(row.keys())

    def test_positive_values(self):
        row = self.synth.synthesize_row("positive_check")
        assert row["Cost Total"] > 0
        assert row["Material TL"] > 0
