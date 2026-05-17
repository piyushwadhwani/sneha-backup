"""
MisShip service — xlsx upload + curated master parquet appender.

Data model
----------
Misship invoices are uploaded as monthly xlsx files. Each upload lives at
    data/raw_temp/YYYY/MM/misship.xlsx
and is promoted to
    data/raw/YYYY/MM/misship.xlsx
via the standard Files/Promote flow (misship is treated as optional in promote).

A cross-month master ledger is built by `build_master_ledger()` by scanning all
promoted monthly raw files and appending them, with **latest source-month wins**
deduping on (invoice_number, domain).  The master is written to
    data/curated/misship_ledger.parquet
and consumed by the SQLMesh `stg_misship_ledger` model via the
`@misship_ledger_select()` macro.

xlsx upload schema (header row, case-insensitive)
-------------------------------------------------
    INVOICE_NUMBER   (required) — UPPER+TRIM applied
    EFFECTIVE_MONTH  (required) — YYYY-MM or YYYYMM
    DOMAIN           (optional) — UPPER+TRIM applied; blank = wildcard
    ORIGINAL_MONTH   (optional) — YYYY-MM; defaults to the upload month
    REASON           (optional)
    NOTES            (optional)

Edits/closes are NOT supported in the UI — adjustments are made by re-uploading
a corrected xlsx for the relevant month and rerunning the pipeline.

# TODO(misship-validation): comprehensive validation pass — see validate.py.
#   * Invoice not found in original-month revenue → error in Validation page.
#   * Multi-domain invoice without explicit DOMAIN → error in Validation.
#   * effective_inv_yyyymm < original_inv_yyyymm → schema error at upload.
#   * Duplicate (invoice_number, domain) across months → warn (latest wins).
#   * Amount differs from revenue-table amount → warn (likely wrong invoice).
#   * Invalid YYYY-MM format / blank invoice_number → schema errors at upload.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from openpyxl import load_workbook

MISSHIP_RAW_FILENAME = "misship.xlsx"
MASTER_PARQUET_RELPATH = "curated/misship_ledger.parquet"

REQUIRED_COLUMNS = {"INVOICE_NUMBER", "EFFECTIVE_MONTH"}
OPTIONAL_COLUMNS = {"DOMAIN", "ORIGINAL_MONTH", "REASON", "NOTES"}
ALL_COLUMNS = REQUIRED_COLUMNS | OPTIONAL_COLUMNS

_YYYYMM_DASH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_YYYYMM_PLAIN_RE = re.compile(r"^\d{4}(0[1-9]|1[0-2])$")


def _normalise_yyyymm(value: Any) -> str:
    """Return canonical 'YYYY-MM' for a YYYY-MM or YYYYMM input. Empty if invalid."""
    if value is None:
        return ""
    s = str(value).strip()
    if not s:
        return ""
    if _YYYYMM_DASH_RE.match(s):
        return s
    if _YYYYMM_PLAIN_RE.match(s):
        return f"{s[:4]}-{s[4:]}"
    return ""


def _to_yyyymm_plain(value: str) -> str:
    """Strip dash from 'YYYY-MM' → 'YYYYMM'. Pass-through if already plain."""
    s = (value or "").replace("-", "")
    return s if _YYYYMM_PLAIN_RE.match(s) else ""


# -------------------------------------------------------------------------
# Read xlsx
# -------------------------------------------------------------------------

@dataclass
class XlsxRow:
    invoice_number: str
    effective_inv_yyyymm: str
    domain: str = ""
    original_inv_yyyymm: str = ""
    reason: str = ""
    notes: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "invoice_number": self.invoice_number,
            "domain": self.domain,
            "original_inv_yyyymm": self.original_inv_yyyymm,
            "effective_inv_yyyymm": self.effective_inv_yyyymm,
            "reason": self.reason,
            "notes": self.notes,
        }


@dataclass
class XlsxReadResult:
    rows: list[XlsxRow] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def read_misship_xlsx(path: str | Path, upload_yyyymm: str = "") -> XlsxReadResult:
    """
    Parse an uploaded misship.xlsx file.

    Parameters
    ----------
    path           Absolute path to the xlsx file (or in-memory file-like via
                   tempfile path).
    upload_yyyymm  Deprecated / informational only.  In earlier versions this
                   was used as the default for ORIGINAL_MONTH; now empty
                   ORIGINAL_MONTH values are preserved and resolved at master
                   build time by looking up the invoice in mart_sqldb_original.
                   The parameter is kept so existing callers don't break.

    Returns an XlsxReadResult with row-level errors collected; the caller
    decides whether to surface them or proceed.  Rows with empty ORIGINAL_MONTH
    are NOT errored here — build_master_ledger() resolves them.  The
    effective >= original check is also deferred when original is empty.
    """
    result = XlsxReadResult()
    path = Path(path)
    if not path.is_file():
        result.errors.append(f"File not found: {path}")
        return result

    try:
        wb = load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        result.errors.append(f"Could not open xlsx: {exc}")
        return result

    try:
        ws = wb.active
        rows_iter = ws.iter_rows(values_only=True)
        try:
            header = next(rows_iter)
        except StopIteration:
            result.errors.append("xlsx has no rows.")
            return result

        header_norm = [str(h).strip().upper() if h is not None else "" for h in header]
        missing = REQUIRED_COLUMNS - set(header_norm)
        if missing:
            result.errors.append(
                f"Missing required column(s): {', '.join(sorted(missing))}. "
                f"Found: {', '.join(c for c in header_norm if c)}"
            )
            return result

        col_idx = {name: i for i, name in enumerate(header_norm) if name in ALL_COLUMNS}

        for row_num, raw in enumerate(rows_iter, start=2):
            if raw is None or all(c is None or str(c).strip() == "" for c in raw):
                continue

            def _cell(name: str) -> str:
                idx = col_idx.get(name)
                if idx is None or idx >= len(raw):
                    return ""
                v = raw[idx]
                return str(v).strip() if v is not None else ""

            inv = _cell("INVOICE_NUMBER").upper()
            if not inv:
                result.errors.append(f"Row {row_num}: INVOICE_NUMBER is blank.")
                continue

            eff_raw = _cell("EFFECTIVE_MONTH")
            eff = _normalise_yyyymm(eff_raw)
            if not eff:
                result.errors.append(
                    f"Row {row_num}: EFFECTIVE_MONTH {eff_raw!r} must be YYYY-MM."
                )
                continue

            dom = _cell("DOMAIN").upper()

            orig_raw = _cell("ORIGINAL_MONTH")
            if orig_raw:
                orig = _normalise_yyyymm(orig_raw)
                if not orig:
                    result.errors.append(
                        f"Row {row_num}: ORIGINAL_MONTH {orig_raw!r} must be YYYY-MM."
                    )
                    continue
                if eff.replace("-", "") < orig.replace("-", ""):
                    result.errors.append(
                        f"Row {row_num}: EFFECTIVE_MONTH ({eff}) must be >= "
                        f"ORIGINAL_MONTH ({orig})."
                    )
                    continue
            else:
                # Blank original — resolved at build time from revenue tables.
                orig = ""

            result.rows.append(XlsxRow(
                invoice_number=inv,
                effective_inv_yyyymm=eff,
                domain=dom,
                original_inv_yyyymm=orig,
                reason=_cell("REASON"),
                notes=_cell("NOTES"),
            ))
    finally:
        wb.close()

    return result


# -------------------------------------------------------------------------
# Master parquet builder
# -------------------------------------------------------------------------

@dataclass
class BuildResult:
    master_path: str
    row_count: int = 0
    source_files: list[str] = field(default_factory=list)
    skipped_files: list[tuple[str, str]] = field(default_factory=list)  # (path, reason)
    duplicates_overridden: int = 0
    errors: list[str] = field(default_factory=list)
    resolved_original_count: int = 0  # rows where original was looked up
    unresolved_original: list[str] = field(default_factory=list)  # invoice@source_month
    ambiguous_original: list[tuple[str, list[str]]] = field(default_factory=list)
    # (invoice@source_month, [candidate months])


def _discover_raw_misship_files(raw_root: Path) -> list[tuple[str, Path]]:
    """Return [(source_yyyymm, path), ...] for every raw misship.xlsx found.

    Sorted ascending by source_yyyymm so that the latest-month-wins dedupe
    iteration is deterministic.
    """
    found: list[tuple[str, Path]] = []
    if not raw_root.is_dir():
        return found
    for year_dir in raw_root.iterdir():
        if not year_dir.is_dir() or not year_dir.name.isdigit():
            continue
        for month_dir in year_dir.iterdir():
            if not month_dir.is_dir() or not month_dir.name.isdigit():
                continue
            f = month_dir / MISSHIP_RAW_FILENAME
            if f.is_file():
                yyyymm = f"{year_dir.name}{month_dir.name.zfill(2)}"
                found.append((yyyymm, f))
    found.sort(key=lambda t: t[0])
    return found


def build_master_ledger(
    raw_root: str | Path,
    master_path: str | Path,
    lookup_original_month: "callable[[str, str], list[str]] | None" = None,
) -> BuildResult:
    """
    Scan raw_root/*/*/misship.xlsx, append all rows, dedupe by
    (invoice_number, domain) keeping the row from the latest source month,
    and write the master parquet.

    Always writes the parquet (even when empty) so downstream sqlmesh can
    rely on the file existing.

    lookup_original_month is an optional callable (invoice, domain) -> list of
    YYYY-MM month strings the invoice appears in across the available revenue
    data.  Used to resolve rows whose ORIGINAL_MONTH was left blank in the
    xlsx:
      * exactly 1 candidate month -> use it
      * 0 candidates              -> unresolved (recorded; row still written
                                     with empty original_inv_yyyymm)
      * >1 candidates             -> ambiguous (recorded; row still written
                                     with empty original_inv_yyyymm — user
                                     must fill ORIGINAL_MONTH in the xlsx)
    When the callable is None, blanks are left as-is and recorded as unresolved.

    Schema written:
        invoice_number              VARCHAR
        domain                      VARCHAR  (UPPER+TRIM; empty = wildcard)
        original_inv_yyyymm         VARCHAR  (YYYY-MM)
        effective_inv_yyyymm        VARCHAR  (YYYY-MM)
        reason                      VARCHAR
        notes                       VARCHAR
        source_month_yyyymm         VARCHAR  (YYYYMM — the upload-month folder)
    """
    raw_root = Path(raw_root)
    master_path = Path(master_path)
    master_path.parent.mkdir(parents=True, exist_ok=True)
    result = BuildResult(master_path=str(master_path))

    files = _discover_raw_misship_files(raw_root)

    # Map of (invoice_number, domain) -> row dict + source_yyyymm.
    # Iterating files in ascending source-month order means later iterations
    # naturally overwrite earlier entries — that's our latest-wins semantics.
    accumulator: dict[tuple[str, str], dict[str, str]] = {}

    for source_yyyymm, f in files:
        result.source_files.append(str(f))
        upload_month_for_file = f"{source_yyyymm[:4]}-{source_yyyymm[4:]}"
        try:
            read_result = read_misship_xlsx(f, upload_yyyymm=upload_month_for_file)
        except Exception as exc:
            result.skipped_files.append((str(f), f"read error: {exc}"))
            continue

        if not read_result.ok:
            result.errors.extend(f"{f.name}: {e}" for e in read_result.errors)

        for row in read_result.rows:
            resolved_original = row.original_inv_yyyymm
            tag = f"{row.invoice_number}@{source_yyyymm}"

            if not resolved_original:
                candidates = _safe_lookup(lookup_original_month, row.invoice_number, row.domain)
                if len(candidates) == 1:
                    resolved_original = candidates[0]
                    result.resolved_original_count += 1
                elif len(candidates) > 1:
                    result.ambiguous_original.append((tag, candidates))
                    result.errors.append(
                        f"{f.name}: invoice {row.invoice_number!r} exists in "
                        f"multiple months {candidates} — add ORIGINAL_MONTH "
                        f"column to the xlsx for this row."
                    )
                    # Leave original empty; row still written so user sees it
                    # in the ledger / validation page.
                else:
                    result.unresolved_original.append(tag)
                    result.errors.append(
                        f"{f.name}: invoice {row.invoice_number!r} not found "
                        f"in any revenue table — original month cannot be "
                        f"resolved.  Fix the invoice number or load the source "
                        f"month first."
                    )

            # Defer-time check: effective >= original (skipped at read time
            # when original was blank).
            if resolved_original and row.effective_inv_yyyymm:
                if row.effective_inv_yyyymm.replace("-", "") < resolved_original.replace("-", ""):
                    result.errors.append(
                        f"{f.name}: invoice {row.invoice_number!r} effective "
                        f"month ({row.effective_inv_yyyymm}) is before resolved "
                        f"original month ({resolved_original})."
                    )

            row_dict = row.to_dict()
            row_dict["original_inv_yyyymm"] = resolved_original

            key = (row.invoice_number, row.domain)
            if key in accumulator:
                result.duplicates_overridden += 1
            accumulator[key] = {
                **row_dict,
                "source_month_yyyymm": source_yyyymm,
            }

    _write_master_parquet(master_path, list(accumulator.values()))
    result.row_count = len(accumulator)
    return result


def _safe_lookup(fn, invoice: str, domain: str) -> list[str]:
    """Call the lookup callable, swallow any exception, return at most a
    sorted list of unique YYYY-MM strings."""
    if fn is None:
        return []
    try:
        raw = fn(invoice, domain) or []
    except Exception:
        return []
    out: set[str] = set()
    for v in raw:
        s = _normalise_yyyymm(v)
        if s:
            out.add(s)
    return sorted(out)


_MASTER_COLUMNS = [
    "invoice_number",
    "domain",
    "original_inv_yyyymm",
    "effective_inv_yyyymm",
    "reason",
    "notes",
    "source_month_yyyymm",
]


def _write_master_parquet(path: Path, rows: list[dict[str, str]]) -> None:
    """Write the master ledger parquet using duckdb (already a hard dep, and
    matches what the sqlmesh macro uses to read it back)."""
    import duckdb

    posix = str(path.resolve()).replace("\\", "/")
    con = duckdb.connect()
    try:
        if rows:
            # Build the VALUES list explicitly so empty strings stay VARCHAR
            # rather than being coerced to NULL.
            placeholders = ",".join(["(" + ",".join(["?"] * len(_MASTER_COLUMNS)) + ")"] * len(rows))
            params: list[str] = []
            for r in rows:
                params.extend(str(r.get(c, "") or "") for c in _MASTER_COLUMNS)
            cols_csv = ",".join(_MASTER_COLUMNS)
            con.execute(
                f"CREATE OR REPLACE TABLE _ledger ({', '.join(c + ' VARCHAR' for c in _MASTER_COLUMNS)})"
            )
            con.executemany(
                f"INSERT INTO _ledger ({cols_csv}) VALUES ({','.join(['?'] * len(_MASTER_COLUMNS))})",
                [tuple(str(r.get(c, "") or "") for c in _MASTER_COLUMNS) for r in rows],
            )
        else:
            con.execute(
                f"CREATE OR REPLACE TABLE _ledger ({', '.join(c + ' VARCHAR' for c in _MASTER_COLUMNS)})"
            )
        con.execute(f"COPY _ledger TO '{posix}' (FORMAT PARQUET)")
    finally:
        con.close()


def load_master_ledger(master_path: str | Path) -> list[dict[str, str]]:
    """Read the curated parquet back into a list of dicts. Returns [] if
    the file does not exist or is empty."""
    master_path = Path(master_path)
    if not master_path.is_file():
        return []
    import duckdb
    posix = str(master_path.resolve()).replace("\\", "/")
    con = duckdb.connect()
    try:
        cur = con.execute(f"SELECT * FROM read_parquet('{posix}')")
        cols = [d[0] for d in cur.description]
        rows = cur.fetchall()
    finally:
        con.close()
    return [dict(zip(cols, r)) for r in rows]


# -------------------------------------------------------------------------
# Upload helper
# -------------------------------------------------------------------------

def save_uploaded_misship(
    file_bytes: bytes,
    raw_temp_root: str | Path,
    yyyymm: str,
) -> Path:
    """
    Save uploaded xlsx bytes to data/raw_temp/YYYY/MM/misship.xlsx.

    Overwrites any existing file in that slot — the user can re-upload to
    correct a mistake before promotion.
    """
    yyyymm = _normalise_yyyymm(yyyymm)
    if not yyyymm:
        raise ValueError(f"Invalid upload month: {yyyymm!r}")
    year, month = yyyymm.split("-")
    target_dir = Path(raw_temp_root) / year / month
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / MISSHIP_RAW_FILENAME
    target.write_bytes(file_bytes)
    return target


# -------------------------------------------------------------------------
# Revenue enrichment (amount + customer lookup at view time)
# -------------------------------------------------------------------------

def enrich_with_revenue(
    rows: list[dict[str, Any]],
    lookup: "callable[[str, str, str], dict[str, Any] | None]",
) -> list[dict[str, Any]]:
    """
    Augment ledger rows with `amount` and `customer` looked up from the
    original-month revenue table.

    Parameters
    ----------
    rows    list of ledger row dicts (as returned by load_master_ledger())
    lookup  callable (invoice_number, domain, original_yyyymm) -> dict or None
            Should return at least {'amount': float, 'customer': str} when found.
            When domain is empty, the lookup should resolve across all domains.

    The original row is preserved; lookup results are merged in. Rows with no
    match get amount=0.0 and a `_unresolved=True` flag for the UI.
    """
    enriched: list[dict[str, Any]] = []
    for row in rows:
        out = dict(row)
        inv = str(row.get("invoice_number", "")).strip().upper()
        dom = str(row.get("domain", "") or "").strip().upper()
        orig = str(row.get("original_inv_yyyymm", "")).strip()
        try:
            match = lookup(inv, dom, orig) if inv and orig else None
        except Exception:
            match = None
        if match:
            out["amount"] = float(match.get("amount", 0) or 0)
            out["customer"] = match.get("customer", "")
            out["_unresolved"] = False
        else:
            out["amount"] = 0.0
            out["customer"] = ""
            out["_unresolved"] = True
        enriched.append(out)
    return enriched
