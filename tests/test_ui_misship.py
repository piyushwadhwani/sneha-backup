"""Tests for MisShip ledger validation rules and CRUD operations."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.ui.services.misship_service import MisShipEntry, MisShipLedger


def make_entry(**kwargs) -> MisShipEntry:
    defaults = dict(
        invoice_number="INV-001",
        original_inv_yyyymm="202501",
        effective_inv_yyyymm="202502",
        customer="Acme",
        amount=1000.0,
        reason="Late shipment",
        status="active",
    )
    defaults.update(kwargs)
    return MisShipEntry(**defaults)


# ---------------------------------------------------------------------------
# Validation rule tests
# ---------------------------------------------------------------------------

def test_blank_invoice_number():
    entry = make_entry(invoice_number="")
    errors = entry.validate()
    assert any("Invoice number" in e for e in errors)


def test_invalid_status():
    entry = make_entry(status="unknown")
    errors = entry.validate()
    assert any("Status" in e for e in errors)


def test_effective_before_original():
    entry = make_entry(original_inv_yyyymm="202503", effective_inv_yyyymm="202501")
    errors = entry.validate()
    assert any("Effective month" in e for e in errors)


def test_effective_equals_original_is_ok():
    entry = make_entry(original_inv_yyyymm="202501", effective_inv_yyyymm="202501")
    errors = entry.validate()
    assert not errors


def test_effective_after_original_is_ok():
    entry = make_entry(original_inv_yyyymm="202501", effective_inv_yyyymm="202506")
    errors = entry.validate()
    assert not errors


def test_duplicate_active_blocked(tmp_path):
    ledger = MisShipLedger(tmp_path)
    e1 = make_entry(invoice_number="INV-DUP")
    errs = ledger.add(e1)
    assert not errs

    e2 = make_entry(invoice_number="INV-DUP")
    errs2 = ledger.add(e2)
    assert any("already exists" in e for e in errs2)


def test_closed_entry_not_blocking_duplicate(tmp_path):
    ledger = MisShipLedger(tmp_path)
    e1 = make_entry(invoice_number="INV-CLOSE")
    ledger.add(e1)
    ledger.deactivate(e1.row_id, "closed")

    e2 = make_entry(invoice_number="INV-CLOSE")
    errs = ledger.add(e2)
    assert not errs, f"Expected no errors but got: {errs}"


# ---------------------------------------------------------------------------
# CRUD tests
# ---------------------------------------------------------------------------

def test_add_and_load(tmp_path):
    ledger = MisShipLedger(tmp_path)
    e = make_entry(invoice_number="INV-100")
    errs = ledger.add(e)
    assert not errs
    entries = ledger.load()
    assert len(entries) == 1
    assert entries[0].invoice_number == "INV-100"


def test_update_effective_month(tmp_path):
    ledger = MisShipLedger(tmp_path)
    e = make_entry(invoice_number="INV-200")
    ledger.add(e)
    errs = ledger.update(e.row_id, {"effective_inv_yyyymm": "202506"})
    assert not errs
    updated = ledger.load()[0]
    assert updated.effective_inv_yyyymm == "202506"


def test_deactivate(tmp_path):
    ledger = MisShipLedger(tmp_path)
    e = make_entry(invoice_number="INV-300")
    ledger.add(e)
    errs = ledger.deactivate(e.row_id, "closed")
    assert not errs
    entry = ledger.load()[0]
    assert entry.status == "closed"


def test_entries_for_month(tmp_path):
    ledger = MisShipLedger(tmp_path)
    e1 = make_entry(invoice_number="INV-A", effective_inv_yyyymm="202503")
    e2 = make_entry(invoice_number="INV-B", effective_inv_yyyymm="202504")
    ledger.add(e1)
    ledger.add(e2)
    march = ledger.entries_for_month("202503")
    assert len(march) == 1
    assert march[0].invoice_number == "INV-A"


def test_delete(tmp_path):
    ledger = MisShipLedger(tmp_path)
    e = make_entry(invoice_number="INV-DEL")
    ledger.add(e)
    ledger.delete(e.row_id)
    assert ledger.load() == []


def test_import_candidates(tmp_path):
    ledger = MisShipLedger(tmp_path)
    candidates = [
        {"invoice_number": "INV-C1", "customer": "Cust A", "amount": "500.00"},
        {"invoice_number": "INV-C2", "customer": "Cust B", "amount": "1200.00"},
        {"invoice_number": "", "customer": "Bad", "amount": "0"},  # blank — should skip
    ]
    added, skipped, errors = ledger.import_candidates(candidates, "202501", "202502")
    assert added == 2
    assert skipped == 1
    assert len(ledger.load()) == 2


def test_import_skips_existing(tmp_path):
    ledger = MisShipLedger(tmp_path)
    e = make_entry(invoice_number="INV-EXIST")
    ledger.add(e)
    candidates = [{"invoice_number": "INV-EXIST", "customer": "X", "amount": "100"}]
    added, skipped, errors = ledger.import_candidates(candidates, "202501", "202502")
    assert added == 0
    assert skipped == 1
