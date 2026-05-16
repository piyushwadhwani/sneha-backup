"""
MisShip ledger service.

The ledger tracks invoices that were shipped but not delivered in the billing
month and should be deferred to a future reporting month. It is stored as a
CSV file at data/misship_ledger.csv.

Business rules enforced here:
  - effective_inv_yyyymm >= original_inv_yyyymm
  - invoice_number cannot be blank
  - No two active rows may share the same (invoice_number, domain).  Two
    rows with the same invoice_number are allowed only if their domains differ.
  - A row with a blank domain conflicts with any other active row for the
    same invoice_number (regardless of that row's domain) — this prevents
    the SQLMesh ledger join from producing ambiguous matches.
  - status must be one of: active, deferred, closed

CSV import format (uploaded by the UI):
    INVOICE_NUMBER, EFFECTIVE_MONTH, DOMAIN
DOMAIN is optional.  When blank, the invoice must resolve to exactly one
domain in the available revenue data (current + finalized).  If it appears in
multiple domains the import flags that row and skips it — the user must
re-upload with DOMAIN filled in.
"""
from __future__ import annotations

import csv
import io
import re
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable

LEDGER_FILENAME = "misship_ledger.csv"
VALID_STATUSES = {"active", "deferred", "closed"}

FIELDNAMES = [
    "row_id",
    "invoice_number",
    "domain",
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

_YYYYMM_DASH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_YYYYMM_PLAIN_RE = re.compile(r"^\d{4}(0[1-9]|1[0-2])$")
# Accepts either YYYY-MM or YYYYMM. Both formats are used in the codebase
# (CSV/UI tend toward YYYY-MM; mart_sqldb.inv_yyyymm and finalized parquet
# paths use YYYYMM). The ledger preserves whichever form the caller passed.
_YYYYMM_RE = re.compile(r"^(\d{4}-(0[1-9]|1[0-2])|\d{4}(0[1-9]|1[0-2]))$")


def _normalise_yyyymm(value: str) -> str:
    """Accept 'YYYY-MM' or 'YYYYMM' and return canonical 'YYYY-MM'."""
    if not value:
        return ""
    s = str(value).strip()
    if _YYYYMM_DASH_RE.match(s):
        return s
    if _YYYYMM_PLAIN_RE.match(s):
        return f"{s[:4]}-{s[4:]}"
    return s  # let validation flag the bad value


@dataclass
class MisShipEntry:
    invoice_number: str
    original_inv_yyyymm: str
    effective_inv_yyyymm: str
    domain: str = ""
    customer: str = ""
    amount: float = 0.0
    reason: str = ""
    status: str = "active"
    notes: str = ""
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    row_id: str = field(default_factory=lambda: str(uuid.uuid4()))

    def _normalised_invoice(self) -> str:
        return self.invoice_number.strip().upper()

    def _normalised_domain(self) -> str:
        return self.domain.strip().upper()

    def validate(self, existing: list["MisShipEntry"] | None = None) -> list[str]:
        errors: list[str] = []
        if not self.invoice_number.strip():
            errors.append("Invoice number cannot be blank.")
        if self.status not in VALID_STATUSES:
            errors.append(f"Status must be one of: {', '.join(sorted(VALID_STATUSES))}.")
        if self.original_inv_yyyymm and not _YYYYMM_RE.match(self.original_inv_yyyymm):
            errors.append(
                f"Original month {self.original_inv_yyyymm!r} must be YYYY-MM."
            )
        if self.effective_inv_yyyymm and not _YYYYMM_RE.match(self.effective_inv_yyyymm):
            errors.append(
                f"Effective month {self.effective_inv_yyyymm!r} must be YYYY-MM."
            )
        if self.original_inv_yyyymm and self.effective_inv_yyyymm:
            # Strip dashes so YYYY-MM vs YYYYMM mixing doesn't break ordering.
            _orig = self.original_inv_yyyymm.replace("-", "")
            _eff = self.effective_inv_yyyymm.replace("-", "")
            if _eff < _orig:
                errors.append(
                    f"Effective month ({self.effective_inv_yyyymm}) must be >= "
                    f"original month ({self.original_inv_yyyymm})."
                )
        if existing:
            my_inv = self._normalised_invoice()
            my_domain = self._normalised_domain()
            for other in existing:
                if other.row_id == self.row_id or other.status != "active":
                    continue
                if other._normalised_invoice() != my_inv:
                    continue
                other_domain = other._normalised_domain()
                # Blank domain on either side conflicts with everything for
                # that invoice — keep the ledger join unambiguous.
                if not my_domain or not other_domain or my_domain == other_domain:
                    label = my_domain or "(any)"
                    errors.append(
                        f"Active entry for invoice {self.invoice_number!r} "
                        f"already exists for domain {label!r}."
                    )
                    break
        return errors


@dataclass
class ImportResult:
    added: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)
    multi_domain_invoices: list[tuple[str, list[str]]] = field(default_factory=list)


class MisShipLedger:
    def __init__(
        self,
        data_root: str | Path,
        domain_lookup: Callable[[str], list[str]] | None = None,
    ):
        """
        Parameters
        ----------
        data_root      directory containing misship_ledger.csv
        domain_lookup  optional callable: invoice_number -> list of domains the
                       invoice appears in across current + finalized revenue.
                       Used by import_csv() to auto-fill / validate DOMAIN.
                       When None, CSV imports require DOMAIN to be explicitly
                       provided in the CSV (blank values will be accepted
                       as wildcards — the ledger join treats NULL domain as
                       'match any domain for this invoice').
        """
        self.path = Path(data_root) / LEDGER_FILENAME
        self._domain_lookup = domain_lookup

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
                        domain=row.get("domain", "") or "",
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
                writer.writerow({k: row.get(k, "") for k in FIELDNAMES})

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
        existing_keys = {
            (e._normalised_invoice(), e._normalised_domain())
            for e in existing if e.status == "active"
        }
        to_add: list[MisShipEntry] = []
        skipped = 0
        errors: list[str] = []
        for row in candidates:
            inv = str(row.get("invoice_number", "")).strip()
            if not inv:
                skipped += 1
                continue
            dom = str(row.get("domain", "") or "").strip()
            key = (inv.upper(), dom.upper())
            if key in existing_keys:
                skipped += 1
                continue
            entry = MisShipEntry(
                invoice_number=inv,
                domain=dom,
                customer=str(row.get("customer", "")),
                amount=float(row.get("amount", 0) or 0),
                original_inv_yyyymm=original_yyyymm,
                effective_inv_yyyymm=effective_yyyymm,
            )
            errs = entry.validate(existing + to_add)
            if errs:
                errors.extend(errs)
                skipped += 1
            else:
                to_add.append(entry)
                existing_keys.add(key)
        self._save(existing + to_add)
        return len(to_add), skipped, errors

    def import_csv(
        self,
        csv_source: str | bytes | io.IOBase | Path,
    ) -> ImportResult:
        """
        Append entries from an uploaded CSV.  Accepted shape:
            INVOICE_NUMBER, EFFECTIVE_MONTH, DOMAIN
        DOMAIN is optional.  EFFECTIVE_MONTH is 'YYYY-MM' (or 'YYYYMM').

        Resolution of original_inv_yyyymm:
          * Looked up via the configured domain_lookup callable when available.
          * The CSV may optionally include ORIGINAL_MONTH to override the lookup
            (useful for tests / data not yet in the revenue tables).

        Domain handling:
          * DOMAIN provided   -> used as-is.  Saved on the row.
          * DOMAIN blank
                + lookup ON  : if exactly 1 domain -> auto-fill, 0 -> error,
                               N>1 -> error (recorded in multi_domain_invoices).
                + lookup OFF : saved blank (treated as wildcard at join time).

        Always appends — never modifies existing rows.  Duplicate
        (invoice_number, domain) pairs are skipped silently.
        """
        rows = list(_iter_csv_rows(csv_source))
        result = ImportResult()
        if not rows:
            result.errors.append("CSV is empty or has no data rows.")
            return result

        existing = self.load()
        existing_keys = {
            (e._normalised_invoice(), e._normalised_domain())
            for e in existing if e.status == "active"
        }
        to_add: list[MisShipEntry] = []

        for idx, raw in enumerate(rows, start=2):  # start=2 because header is row 1
            row = {(k or "").strip().upper(): (v or "").strip() for k, v in raw.items()}
            inv = row.get("INVOICE_NUMBER", "")
            eff_raw = row.get("EFFECTIVE_MONTH", "")
            dom = row.get("DOMAIN", "")
            orig_override = row.get("ORIGINAL_MONTH", "")

            if not inv:
                result.errors.append(f"Row {idx}: INVOICE_NUMBER is blank.")
                result.skipped += 1
                continue

            eff = _normalise_yyyymm(eff_raw)
            if not _YYYYMM_RE.match(eff):
                result.errors.append(
                    f"Row {idx}: EFFECTIVE_MONTH {eff_raw!r} must be YYYY-MM."
                )
                result.skipped += 1
                continue

            # Resolve original month + domain via lookup when needed.
            resolved_domain = dom
            resolved_original = _normalise_yyyymm(orig_override) if orig_override else ""

            if self._domain_lookup is not None and (not dom or not resolved_original):
                try:
                    matches = self._domain_lookup(inv) or []
                except Exception as exc:  # lookup failure should not crash import
                    result.errors.append(
                        f"Row {idx}: domain lookup failed for {inv!r}: {exc}"
                    )
                    result.skipped += 1
                    continue

                if not dom:
                    domains_for_inv = sorted({m[0] for m in matches})
                    if not domains_for_inv:
                        result.errors.append(
                            f"Row {idx}: invoice {inv!r} not found in any "
                            f"domain — provide DOMAIN in the CSV or load the "
                            f"source month first."
                        )
                        result.skipped += 1
                        continue
                    if len(domains_for_inv) > 1:
                        result.errors.append(
                            f"Row {idx}: invoice {inv!r} exists in multiple "
                            f"domains {domains_for_inv} — specify DOMAIN."
                        )
                        result.multi_domain_invoices.append((inv, domains_for_inv))
                        result.skipped += 1
                        continue
                    resolved_domain = domains_for_inv[0]

                if not resolved_original:
                    candidates = [
                        m[1] for m in matches
                        if not resolved_domain
                        or m[0].upper() == resolved_domain.upper()
                    ]
                    if candidates:
                        resolved_original = candidates[0]

            # If we still don't know the original month, derive from effective
            # (caller intent is "defer from this month forward").  Validation
            # then ensures effective >= original.
            if not resolved_original:
                resolved_original = eff

            key = (inv.strip().upper(), (resolved_domain or "").strip().upper())
            if key in existing_keys:
                result.skipped += 1
                continue

            entry = MisShipEntry(
                invoice_number=inv,
                domain=resolved_domain,
                original_inv_yyyymm=resolved_original,
                effective_inv_yyyymm=eff,
                reason="csv_import",
            )
            errs = entry.validate(existing + to_add)
            if errs:
                result.errors.extend(f"Row {idx}: {e}" for e in errs)
                result.skipped += 1
                continue

            to_add.append(entry)
            existing_keys.add(key)
            result.added += 1

        if to_add:
            self._save(existing + to_add)
        return result


def _iter_csv_rows(csv_source: str | bytes | io.IOBase | Path) -> Iterable[dict[str, str]]:
    """Yield dict rows from a CSV provided as a path, raw bytes/str, or file-like."""
    if isinstance(csv_source, Path):
        with csv_source.open("r", newline="", encoding="utf-8-sig") as fh:
            yield from csv.DictReader(fh)
        return
    if isinstance(csv_source, bytes):
        text = csv_source.decode("utf-8-sig")
        yield from csv.DictReader(io.StringIO(text))
        return
    if isinstance(csv_source, str):
        # Disambiguate: treat as file path only if it points to an existing file.
        candidate = Path(csv_source)
        if candidate.is_file():
            with candidate.open("r", newline="", encoding="utf-8-sig") as fh:
                yield from csv.DictReader(fh)
            return
        yield from csv.DictReader(io.StringIO(csv_source))
        return
    # File-like
    data = csv_source.read()
    if isinstance(data, bytes):
        data = data.decode("utf-8-sig")
    yield from csv.DictReader(io.StringIO(data))
