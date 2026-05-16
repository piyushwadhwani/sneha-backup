"""
MisShip ledger service.

The ledger tracks invoices that were shipped but not delivered in the billing
month and should be deferred to a future reporting month. It is stored as a
CSV file at data/misship_ledger.csv.

Business rules enforced here:
  - effective_inv_yyyymm >= original_inv_yyyymm
  - invoice_number cannot be blank
  - No two active rows may share the same invoice_number
  - status must be one of: active, deferred, closed
"""
from __future__ import annotations

import csv
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

LEDGER_FILENAME = "misship_ledger.csv"
VALID_STATUSES = {"active", "deferred", "closed"}

FIELDNAMES = [
    "row_id",
    "invoice_number",
    "customer",
    "amount",
    "original_inv_yyyymm",
    "effective_inv_yyyymm",
    "reason",
    "status",
    "notes",
    "created_at",
    "updated_at",
]


@dataclass
class MisShipEntry:
    invoice_number: str
    original_inv_yyyymm: str
    effective_inv_yyyymm: str
    customer: str = ""
    amount: float = 0.0
    reason: str = ""
    status: str = "active"
    notes: str = ""
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    row_id: str = field(default_factory=lambda: str(uuid.uuid4()))

    def validate(self, existing: list["MisShipEntry"] | None = None) -> list[str]:
        errors: list[str] = []
        if not self.invoice_number.strip():
            errors.append("Invoice number cannot be blank.")
        if self.status not in VALID_STATUSES:
            errors.append(f"Status must be one of: {', '.join(sorted(VALID_STATUSES))}.")
        if self.original_inv_yyyymm and self.effective_inv_yyyymm:
            if self.effective_inv_yyyymm < self.original_inv_yyyymm:
                errors.append(
                    f"Effective month ({self.effective_inv_yyyymm}) must be >= "
                    f"original month ({self.original_inv_yyyymm})."
                )
        if existing:
            duplicates = [
                e for e in existing
                if e.invoice_number == self.invoice_number
                and e.status == "active"
                and e.row_id != self.row_id
            ]
            if duplicates:
                errors.append(
                    f"Active entry for invoice {self.invoice_number!r} already exists."
                )
        return errors


class MisShipLedger:
    def __init__(self, data_root: str | Path):
        self.path = Path(data_root) / LEDGER_FILENAME

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    def load(self) -> list[MisShipEntry]:
        if not self.path.is_file():
            return []
        entries: list[MisShipEntry] = []
        with self.path.open("r", newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                try:
                    entries.append(MisShipEntry(
                        row_id=row.get("row_id", str(uuid.uuid4())),
                        invoice_number=row.get("invoice_number", ""),
                        customer=row.get("customer", ""),
                        amount=float(row.get("amount") or 0),
                        original_inv_yyyymm=row.get("original_inv_yyyymm", ""),
                        effective_inv_yyyymm=row.get("effective_inv_yyyymm", ""),
                        reason=row.get("reason", ""),
                        status=row.get("status", "active"),
                        notes=row.get("notes", ""),
                        created_at=row.get("created_at", ""),
                        updated_at=row.get("updated_at", ""),
                    ))
                except (ValueError, KeyError):
                    continue
        return entries

    def entries_for_month(self, yyyymm: str) -> list[MisShipEntry]:
        """Return active entries where effective_inv_yyyymm == yyyymm."""
        return [e for e in self.load() if e.effective_inv_yyyymm == yyyymm and e.status == "active"]

    # ------------------------------------------------------------------
    # Write
    # ------------------------------------------------------------------

    def _save(self, entries: list[MisShipEntry]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=FIELDNAMES)
            writer.writeheader()
            for e in entries:
                row = asdict(e)
                writer.writerow({k: row[k] for k in FIELDNAMES})

    def add(self, entry: MisShipEntry) -> list[str]:
        """Add a new entry. Returns validation errors (empty = success)."""
        existing = self.load()
        errors = entry.validate(existing)
        if errors:
            return errors
        self._save(existing + [entry])
        return []

    def update(self, row_id: str, updates: dict[str, Any]) -> list[str]:
        """Update fields on an existing entry by row_id."""
        entries = self.load()
        target = next((e for e in entries if e.row_id == row_id), None)
        if target is None:
            return [f"Entry {row_id} not found."]
        for k, v in updates.items():
            if hasattr(target, k):
                setattr(target, k, v)
        target.updated_at = datetime.now().isoformat(timespec="seconds")
        errors = target.validate([e for e in entries if e.row_id != row_id])
        if errors:
            return errors
        self._save(entries)
        return []

    def deactivate(self, row_id: str, new_status: str = "closed") -> list[str]:
        """Change status of an entry to closed (or deferred)."""
        if new_status not in VALID_STATUSES:
            return [f"Invalid status: {new_status}"]
        return self.update(row_id, {"status": new_status})

    def delete(self, row_id: str) -> None:
        """Permanently remove an entry."""
        entries = [e for e in self.load() if e.row_id != row_id]
        self._save(entries)

    # ------------------------------------------------------------------
    # Import helpers
    # ------------------------------------------------------------------

    def import_candidates(
        self,
        candidates: list[dict[str, Any]],
        original_yyyymm: str,
        effective_yyyymm: str,
    ) -> tuple[int, int, list[str]]:
        """
        Bulk-import candidate rows (dicts with invoice_number, customer, amount).
        Returns (added, skipped, errors).
        """
        existing = self.load()
        existing_inv = {e.invoice_number for e in existing if e.status == "active"}
        to_add: list[MisShipEntry] = []
        skipped = 0
        errors: list[str] = []
        for row in candidates:
            inv = str(row.get("invoice_number", "")).strip()
            if not inv:
                skipped += 1
                continue
            if inv in existing_inv:
                skipped += 1
                continue
            entry = MisShipEntry(
                invoice_number=inv,
                customer=str(row.get("customer", "")),
                amount=float(row.get("amount", 0) or 0),
                original_inv_yyyymm=original_yyyymm,
                effective_inv_yyyymm=effective_yyyymm,
            )
            errs = entry.validate(existing + to_add)
            if errs:
                errors.extend(errs)
            else:
                to_add.append(entry)
                existing_inv.add(inv)
        self._save(existing + to_add)
        return len(to_add), skipped, errors
