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


# ---------------------------------------------------------------------------
# Domain handling tests
# ---------------------------------------------------------------------------

def test_domain_field_roundtrips_through_csv(tmp_path):
    ledger = MisShipLedger(tmp_path)
    e = make_entry(invoice_number="INV-DOM", domain="HSIOUSA")
    assert not ledger.add(e)
    loaded = ledger.load()
    assert len(loaded) == 1
    assert loaded[0].domain == "HSIOUSA"


def test_duplicate_allowed_across_different_domains(tmp_path):
    ledger = MisShipLedger(tmp_path)
    e1 = make_entry(invoice_number="INV-SHARED", domain="HSIOUSA")
    e2 = make_entry(invoice_number="INV-SHARED", domain="HSIOCHN")
    assert not ledger.add(e1)
    assert not ledger.add(e2)
    assert len(ledger.load()) == 2


def test_duplicate_blocked_within_same_domain(tmp_path):
    ledger = MisShipLedger(tmp_path)
    e1 = make_entry(invoice_number="INV-CONFLICT", domain="HSIOUSA")
    e2 = make_entry(invoice_number="INV-CONFLICT", domain="HSIOUSA")
    assert not ledger.add(e1)
    errs = ledger.add(e2)
    assert any("already exists" in e for e in errs)


def test_blank_domain_conflicts_with_specific_domain(tmp_path):
    ledger = MisShipLedger(tmp_path)
    e1 = make_entry(invoice_number="INV-MIX", domain="HSIOUSA")
    assert not ledger.add(e1)
    # A blank-domain (wildcard) entry would create an ambiguous join
    e2 = make_entry(invoice_number="INV-MIX", domain="")
    errs = ledger.add(e2)
    assert any("already exists" in e for e in errs)


def test_blank_domain_conflicts_with_blank_domain(tmp_path):
    ledger = MisShipLedger(tmp_path)
    e1 = make_entry(invoice_number="INV-BL", domain="")
    assert not ledger.add(e1)
    e2 = make_entry(invoice_number="INV-BL", domain="")
    errs = ledger.add(e2)
    assert any("already exists" in e for e in errs)


# ---------------------------------------------------------------------------
# CSV import tests
# ---------------------------------------------------------------------------

def _csv(text: str) -> bytes:
    return text.encode("utf-8")


def test_import_csv_happy_path_with_lookup(tmp_path):
    def lookup(invoice):
        data = {"INV001": [("HSIOUSA", "2026-04")]}
        return data.get(invoice.upper(), [])

    ledger = MisShipLedger(tmp_path, domain_lookup=lookup)
    csv_text = "INVOICE_NUMBER,EFFECTIVE_MONTH,DOMAIN\nINV001,2026-05,\n"
    result = ledger.import_csv(_csv(csv_text))

    assert result.added == 1
    assert result.skipped == 0
    assert result.errors == []
    rows = ledger.load()
    assert rows[0].domain == "HSIOUSA"
    assert rows[0].original_inv_yyyymm == "2026-04"
    assert rows[0].effective_inv_yyyymm == "2026-05"


def test_import_csv_multi_domain_flags_invoice(tmp_path):
    def lookup(invoice):
        return [("HSIOUSA", "2026-04"), ("HSIOCHN", "2026-04")]

    ledger = MisShipLedger(tmp_path, domain_lookup=lookup)
    csv_text = "INVOICE_NUMBER,EFFECTIVE_MONTH,DOMAIN\nINV-AMBIG,2026-05,\n"
    result = ledger.import_csv(_csv(csv_text))

    assert result.added == 0
    assert result.skipped == 1
    assert result.multi_domain_invoices, "expected multi-domain invoice to be flagged"
    inv, doms = result.multi_domain_invoices[0]
    assert inv == "INV-AMBIG"
    assert set(doms) == {"HSIOUSA", "HSIOCHN"}
    assert any("multiple domains" in e for e in result.errors)


def test_import_csv_unknown_invoice_with_lookup(tmp_path):
    def lookup(invoice):
        return []

    ledger = MisShipLedger(tmp_path, domain_lookup=lookup)
    csv_text = "INVOICE_NUMBER,EFFECTIVE_MONTH,DOMAIN\nINV-UNKNOWN,2026-05,\n"
    result = ledger.import_csv(_csv(csv_text))

    assert result.added == 0
    assert result.skipped == 1
    assert any("not found in any domain" in e for e in result.errors)


def test_import_csv_with_explicit_domain_no_lookup(tmp_path):
    # No domain_lookup passed; DOMAIN must be in the CSV.
    ledger = MisShipLedger(tmp_path)
    csv_text = (
        "INVOICE_NUMBER,EFFECTIVE_MONTH,DOMAIN\n"
        "INV-X,2026-05,HSIOUSA\n"
        "INV-Y,2026-05,HSIOCHN\n"
    )
    result = ledger.import_csv(_csv(csv_text))
    assert result.added == 2
    rows = sorted(ledger.load(), key=lambda r: r.invoice_number)
    assert rows[0].domain == "HSIOUSA"
    assert rows[1].domain == "HSIOCHN"


def test_import_csv_effective_before_original_rejected(tmp_path):
    def lookup(invoice):
        return [("HSIOUSA", "2026-06")]

    ledger = MisShipLedger(tmp_path, domain_lookup=lookup)
    csv_text = "INVOICE_NUMBER,EFFECTIVE_MONTH,DOMAIN\nINV-PAST,2026-05,\n"
    result = ledger.import_csv(_csv(csv_text))
    assert result.added == 0
    assert result.skipped == 1
    assert any("must be >=" in e for e in result.errors)


def test_import_csv_skips_duplicate_invoice_domain(tmp_path):
    ledger = MisShipLedger(tmp_path)
    csv_text = (
        "INVOICE_NUMBER,EFFECTIVE_MONTH,DOMAIN\n"
        "INV-DUP,2026-05,HSIOUSA\n"
        "INV-DUP,2026-05,HSIOUSA\n"  # second row is a duplicate
    )
    result = ledger.import_csv(_csv(csv_text))
    assert result.added == 1
    assert result.skipped == 1


def test_import_csv_bad_effective_month_rejected(tmp_path):
    ledger = MisShipLedger(tmp_path)
    csv_text = "INVOICE_NUMBER,EFFECTIVE_MONTH,DOMAIN\nINV-BAD,bad-month,HSIOUSA\n"
    result = ledger.import_csv(_csv(csv_text))
    assert result.added == 0
    assert result.skipped == 1
    assert any("must be YYYY-MM" in e for e in result.errors)


def test_import_csv_accepts_yyyymm_no_dash(tmp_path):
    ledger = MisShipLedger(tmp_path)
    csv_text = "INVOICE_NUMBER,EFFECTIVE_MONTH,DOMAIN\nINV-PLAIN,202605,HSIOUSA\n"
    result = ledger.import_csv(_csv(csv_text))
    assert result.added == 1
    assert ledger.load()[0].effective_inv_yyyymm == "2026-05"


def test_import_csv_empty_file_reports_error(tmp_path):
    ledger = MisShipLedger(tmp_path)
    result = ledger.import_csv(_csv(""))
    assert result.added == 0
    assert result.errors
