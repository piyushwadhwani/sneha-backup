"""Tests for the misship xlsx reader and master parquet appender."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from openpyxl import Workbook

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.ui.services.misship_service import (
    MISSHIP_RAW_FILENAME,
    XlsxRow,
    build_master_ledger,
    enrich_with_revenue,
    load_master_ledger,
    read_misship_xlsx,
    save_uploaded_misship,
)


# -------------------------------------------------------------------------
# xlsx helpers
# -------------------------------------------------------------------------

def _write_misship_xlsx(path: Path, rows: list[dict]) -> None:
    wb = Workbook()
    ws = wb.active
    headers = ["INVOICE_NUMBER", "EFFECTIVE_MONTH", "DOMAIN", "ORIGINAL_MONTH", "REASON", "NOTES"]
    ws.append(headers)
    for r in rows:
        ws.append([r.get(h, "") for h in headers])
    wb.save(path)


def _seed_raw_misship(raw_root: Path, yyyymm: str, rows: list[dict]) -> Path:
    year, month = yyyymm[:4], yyyymm[4:]
    folder = raw_root / year / month
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / MISSHIP_RAW_FILENAME
    _write_misship_xlsx(path, rows)
    return path


# -------------------------------------------------------------------------
# read_misship_xlsx
# -------------------------------------------------------------------------

def test_read_basic(tmp_path):
    p = tmp_path / "m.xlsx"
    _write_misship_xlsx(p, [
        {"INVOICE_NUMBER": "INV-1", "EFFECTIVE_MONTH": "2026-06", "DOMAIN": "HSIOUSA"},
        {"INVOICE_NUMBER": "inv-2", "EFFECTIVE_MONTH": "202607",  "DOMAIN": ""},
    ])
    result = read_misship_xlsx(p, upload_yyyymm="2026-05")
    assert result.ok, result.errors
    assert len(result.rows) == 2
    assert result.rows[0].invoice_number == "INV-1"
    assert result.rows[0].domain == "HSIOUSA"
    assert result.rows[1].invoice_number == "INV-2"
    assert result.rows[1].domain == ""
    assert result.rows[1].effective_inv_yyyymm == "2026-07"
    # ORIGINAL_MONTH absent in the xlsx — left empty for build-time resolution
    # against revenue tables (no longer defaulted to upload month).
    assert result.rows[0].original_inv_yyyymm == ""
    assert result.rows[1].original_inv_yyyymm == ""


def test_read_explicit_original_month_preserved(tmp_path):
    p = tmp_path / "m.xlsx"
    _write_misship_xlsx(p, [
        {"INVOICE_NUMBER": "INV-1", "EFFECTIVE_MONTH": "2026-06",
         "DOMAIN": "HSIOUSA", "ORIGINAL_MONTH": "2026-04"},
    ])
    result = read_misship_xlsx(p, upload_yyyymm="2026-05")
    assert result.ok, result.errors
    assert result.rows[0].original_inv_yyyymm == "2026-04"


def test_blank_invoice_is_error(tmp_path):
    p = tmp_path / "m.xlsx"
    _write_misship_xlsx(p, [{"INVOICE_NUMBER": "", "EFFECTIVE_MONTH": "2026-06"}])
    result = read_misship_xlsx(p, upload_yyyymm="2026-05")
    assert not result.ok
    assert any("INVOICE_NUMBER" in e for e in result.errors)


def test_invalid_effective_month_is_error(tmp_path):
    p = tmp_path / "m.xlsx"
    _write_misship_xlsx(p, [{"INVOICE_NUMBER": "INV-1", "EFFECTIVE_MONTH": "06-2026"}])
    result = read_misship_xlsx(p, upload_yyyymm="2026-05")
    assert not result.ok
    assert any("EFFECTIVE_MONTH" in e for e in result.errors)


def test_effective_before_original_is_error(tmp_path):
    p = tmp_path / "m.xlsx"
    _write_misship_xlsx(p, [{
        "INVOICE_NUMBER": "INV-1",
        "EFFECTIVE_MONTH": "2026-04",
        "ORIGINAL_MONTH": "2026-06",
    }])
    result = read_misship_xlsx(p, upload_yyyymm="2026-05")
    assert not result.ok
    assert any("EFFECTIVE_MONTH" in e for e in result.errors)


def test_missing_required_column_is_error(tmp_path):
    p = tmp_path / "m.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(["INVOICE_NUMBER", "DOMAIN"])
    ws.append(["INV-1", "HSIOUSA"])
    wb.save(p)
    result = read_misship_xlsx(p, upload_yyyymm="2026-05")
    assert not result.ok
    assert any("EFFECTIVE_MONTH" in e for e in result.errors)


# -------------------------------------------------------------------------
# build_master_ledger
# -------------------------------------------------------------------------

def test_build_master_appends_and_dedupes_latest_wins(tmp_path):
    raw_root = tmp_path / "raw"
    master_path = tmp_path / "curated" / "misship_ledger.parquet"

    _seed_raw_misship(raw_root, "202604", [
        {"INVOICE_NUMBER": "INV-A", "EFFECTIVE_MONTH": "2026-05", "DOMAIN": "HSIOUSA"},
        {"INVOICE_NUMBER": "INV-B", "EFFECTIVE_MONTH": "2026-06", "DOMAIN": "HSIOCHN"},
    ])
    # Same (INV-A, HSIOUSA) reappears in May with a different effective month —
    # latest source month wins.
    _seed_raw_misship(raw_root, "202605", [
        {"INVOICE_NUMBER": "INV-A", "EFFECTIVE_MONTH": "2026-08", "DOMAIN": "HSIOUSA"},
        {"INVOICE_NUMBER": "INV-C", "EFFECTIVE_MONTH": "2026-07", "DOMAIN": ""},
    ])

    result = build_master_ledger(raw_root, master_path)
    assert master_path.is_file()
    assert result.row_count == 3  # A (from May), B (from Apr), C (from May)
    assert result.duplicates_overridden == 1
    assert len(result.source_files) == 2

    rows = load_master_ledger(master_path)
    by_key = {(r["invoice_number"], r["domain"]): r for r in rows}
    assert by_key[("INV-A", "HSIOUSA")]["effective_inv_yyyymm"] == "2026-08"
    assert by_key[("INV-A", "HSIOUSA")]["source_month_yyyymm"] == "202605"
    assert by_key[("INV-B", "HSIOCHN")]["effective_inv_yyyymm"] == "2026-06"
    assert by_key[("INV-C", "")]["effective_inv_yyyymm"] == "2026-07"


def test_build_master_writes_empty_parquet_when_no_files(tmp_path):
    raw_root = tmp_path / "raw"
    raw_root.mkdir()
    master_path = tmp_path / "curated" / "misship_ledger.parquet"

    result = build_master_ledger(raw_root, master_path)
    assert master_path.is_file()
    assert result.row_count == 0
    assert load_master_ledger(master_path) == []


def test_build_master_resolves_blank_original_via_lookup(tmp_path):
    raw_root = tmp_path / "raw"
    master_path = tmp_path / "curated" / "misship_ledger.parquet"

    _seed_raw_misship(raw_root, "202605", [
        {"INVOICE_NUMBER": "INV-A", "EFFECTIVE_MONTH": "2026-08", "DOMAIN": "HSIOUSA"},
    ])

    calls = []
    def lookup(invoice, domain):
        calls.append((invoice, domain))
        return ["2026-04"]  # invoice was billed in April per revenue tables

    result = build_master_ledger(raw_root, master_path, lookup_original_month=lookup)
    assert calls == [("INV-A", "HSIOUSA")]
    assert result.resolved_original_count == 1
    assert not result.unresolved_original
    assert not result.ambiguous_original
    rows = load_master_ledger(master_path)
    assert rows[0]["original_inv_yyyymm"] == "2026-04"


def test_build_master_records_unresolved_when_lookup_finds_nothing(tmp_path):
    raw_root = tmp_path / "raw"
    master_path = tmp_path / "curated" / "misship_ledger.parquet"

    _seed_raw_misship(raw_root, "202605", [
        {"INVOICE_NUMBER": "INV-X", "EFFECTIVE_MONTH": "2026-08", "DOMAIN": "HSIOUSA"},
    ])
    result = build_master_ledger(raw_root, master_path, lookup_original_month=lambda i, d: [])
    assert len(result.unresolved_original) == 1
    assert "INV-X" in result.unresolved_original[0]
    rows = load_master_ledger(master_path)
    # Row still written with empty original so it shows up in the ledger.
    assert rows[0]["original_inv_yyyymm"] == ""


def test_build_master_records_ambiguous_when_lookup_returns_multiple(tmp_path):
    raw_root = tmp_path / "raw"
    master_path = tmp_path / "curated" / "misship_ledger.parquet"

    _seed_raw_misship(raw_root, "202605", [
        {"INVOICE_NUMBER": "INV-D", "EFFECTIVE_MONTH": "2026-08", "DOMAIN": "HSIOUSA"},
    ])
    result = build_master_ledger(
        raw_root, master_path,
        lookup_original_month=lambda i, d: ["2026-02", "2026-04"],
    )
    assert len(result.ambiguous_original) == 1
    inv_tag, cands = result.ambiguous_original[0]
    assert "INV-D" in inv_tag
    assert cands == ["2026-02", "2026-04"]
    rows = load_master_ledger(master_path)
    assert rows[0]["original_inv_yyyymm"] == ""


def test_build_master_explicit_original_skips_lookup(tmp_path):
    raw_root = tmp_path / "raw"
    master_path = tmp_path / "curated" / "misship_ledger.parquet"

    _seed_raw_misship(raw_root, "202605", [
        {"INVOICE_NUMBER": "INV-E", "EFFECTIVE_MONTH": "2026-08",
         "DOMAIN": "HSIOUSA", "ORIGINAL_MONTH": "2026-03"},
    ])
    calls = []
    def lookup(invoice, domain):
        calls.append((invoice, domain))
        return ["2026-01"]

    result = build_master_ledger(raw_root, master_path, lookup_original_month=lookup)
    # Lookup must NOT be called when xlsx already has ORIGINAL_MONTH.
    assert calls == []
    assert result.resolved_original_count == 0
    rows = load_master_ledger(master_path)
    assert rows[0]["original_inv_yyyymm"] == "2026-03"


def test_build_master_collects_row_errors_but_continues(tmp_path):
    raw_root = tmp_path / "raw"
    master_path = tmp_path / "curated" / "misship_ledger.parquet"

    _seed_raw_misship(raw_root, "202605", [
        {"INVOICE_NUMBER": "INV-OK", "EFFECTIVE_MONTH": "2026-06", "DOMAIN": ""},
        {"INVOICE_NUMBER": "",        "EFFECTIVE_MONTH": "2026-06", "DOMAIN": ""},  # bad
    ])
    result = build_master_ledger(raw_root, master_path)
    assert result.row_count == 1
    assert any("INVOICE_NUMBER" in e for e in result.errors)


# -------------------------------------------------------------------------
# save_uploaded_misship
# -------------------------------------------------------------------------

def test_save_uploaded_writes_to_month_folder(tmp_path):
    payload = b"fake-xlsx-bytes"
    raw_temp = tmp_path / "raw_temp"
    target = save_uploaded_misship(payload, raw_temp, "2026-05")
    assert target == raw_temp / "2026" / "05" / MISSHIP_RAW_FILENAME
    assert target.read_bytes() == payload


def test_save_uploaded_rejects_bad_month(tmp_path):
    with pytest.raises(ValueError):
        save_uploaded_misship(b"x", tmp_path, yyyymm="2026-13")


# -------------------------------------------------------------------------
# enrich_with_revenue
# -------------------------------------------------------------------------

def test_enrich_marks_unresolved_when_lookup_returns_none():
    rows = [{
        "invoice_number": "INV-X",
        "domain": "HSIOUSA",
        "original_inv_yyyymm": "2026-05",
        "effective_inv_yyyymm": "2026-06",
    }]
    enriched = enrich_with_revenue(rows, lookup=lambda i, d, o: None)
    assert enriched[0]["amount"] == 0.0
    assert enriched[0]["customer"] == ""
    assert enriched[0]["_unresolved"] is True


def test_enrich_fills_amount_and_customer_on_match():
    rows = [{
        "invoice_number": "INV-X",
        "domain": "HSIOUSA",
        "original_inv_yyyymm": "2026-05",
        "effective_inv_yyyymm": "2026-06",
    }]
    enriched = enrich_with_revenue(
        rows,
        lookup=lambda i, d, o: {"amount": 1234.5, "customer": "Acme"},
    )
    assert enriched[0]["amount"] == 1234.5
    assert enriched[0]["customer"] == "Acme"
    assert enriched[0]["_unresolved"] is False
