from __future__ import annotations

import argparse
import sys
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pandas as pd
from colorama import Fore, Style, init


if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from src.config_loader import ConfigError, load_settings
    from src.config import DEFAULT_SCHEMA
else:
    from .config_loader import ConfigError, load_settings
    from .config import DEFAULT_SCHEMA


init(autoreset=True)

# RAW_SPECS and MAPPING_SPECS are derived from the single source of truth in
# src/config.py (DEFAULT_SCHEMA). Do not add column definitions here — edit
# DEFAULT_SCHEMA in config.py instead.
RAW_SPECS = DEFAULT_SCHEMA.raw_specs()
MAPPING_SPECS = DEFAULT_SCHEMA.mapping_specs()


@dataclass
class ValidationError:
    level: str
    check_name: str
    message: str
    detail: str = ""


@dataclass
class ValidationReport:
    passed: bool
    errors: list[ValidationError]
    warnings: list[ValidationError]
    row_counts: dict = field(default_factory=dict)
    checks_run: int = 0


class ValidationFailedError(Exception):
    def __init__(self, report):
        super().__init__("Validation failed.")
        self.report = report


def _enabled_dataset_keys(config: dict) -> set[str]:
    """
    Return the set of raw dataset keys (matching RAW_SPECS keys: 'revenue',
    'order_backlog', 'gl') whose download source is enabled in settings.xlsx.

    A dataset is considered enabled if ANY of its download sources has
    enabled=True, OR if no download_sources are configured at all (legacy /
    manual-only setups where everything is assumed present).
    """
    sources = config.get("download_sources", {})
    if not sources:
        return set(RAW_SPECS.keys())  # legacy: validate everything

    # Map source keys to dataset keys by their report_type or key prefix.
    # Keys in download_sources that share a dataset are grouped by the
    # leading word before the first underscore (revenue_, backlog_, gl_).
    # The legacy manual sources use exact names: 'revenue', 'order_backlog', 'gl_transactions'.
    enabled: set[str] = set()
    for src_key, src_val in sources.items():
        if not src_val.get("enabled"):
            continue
        # Map source key → dataset key
        sk = src_key.lower()
        if sk.startswith("revenue") or "revenue" in sk:
            enabled.add("revenue")
        if sk.startswith("backlog") or "backlog" in sk or sk == "order_backlog":
            enabled.add("order_backlog")
        if sk.startswith("gl") or "gl_" in sk or sk == "gl_transactions":
            enabled.add("gl")
    return enabled


class ValidationRunner:
    def __init__(self, month: str, config: dict):
        self.month = _require_month(month)
        self.config = config
        self.paths = config["paths"]
        self.thresholds = config.get("thresholds", {})
        self.errors: list[ValidationError] = []
        self.warnings: list[ValidationError] = []
        self.row_counts: dict[str, int] = {}
        self.checks_run = 0

        year, month_number = self.month.split("-")
        self.month_start = pd.Timestamp(datetime(int(year), int(month_number), 1))
        self.month_end = pd.Timestamp(datetime(int(year), int(month_number), monthrange(int(year), int(month_number))[1]))

        self.raw_frames: dict[str, pd.DataFrame] = {}
        self.mapping_frames: dict[str, pd.DataFrame] = {}

        # Only validate datasets whose download sources are enabled in settings
        self._enabled_datasets = _enabled_dataset_keys(config)

    def build_report(self) -> ValidationReport:
        return ValidationReport(
            passed=not self.errors,
            errors=self.errors,
            warnings=self.warnings,
            row_counts=self.row_counts,
            checks_run=self.checks_run,
        )

    def run(self) -> ValidationReport:
        self._check_raw_file_existence_and_loads()
        self._check_raw_columns()
        self._check_row_count_minimums()
        self._check_nulls()
        self._check_value_ranges()
        self._check_dates()
        self._check_mapping_snapshot_and_loads()
        self._check_mapping_columns()
        self._check_mapping_duplicates()
        self._check_referential_integrity()
        self._check_misship_unresolved_invoices()

        report = self.build_report()
        self._print_summary(report)
        if report.errors:
            raise ValidationFailedError(report)
        return report

    def _record(self, level: str, check_name: str, message: str, detail: str = "") -> None:
        error = ValidationError(level=level, check_name=check_name, message=message, detail=detail)
        if level == "ERROR":
            self.errors.append(error)
        elif level == "WARN":
            self.warnings.append(error)

    def _emit(self, check_name: str, status: str, detail: str = "") -> None:
        self.checks_run += 1
        color = {
            "PASS": Fore.GREEN,
            "WARN": Fore.YELLOW,
            "ERROR": Fore.RED,
        }[status]
        left = f"  Checking {check_name}..."
        print(f"{left:<48}{detail:<18}{color}{status}{Style.RESET_ALL}")

    def _emit_pass(self, check_name: str, detail: str = "") -> None:
        self._emit(check_name, "PASS", detail)

    def _emit_warn(self, check_name: str, message: str, detail: str = "", record_detail: str = "") -> None:
        self._record("WARN", check_name, message, record_detail or detail)
        self._emit(check_name, "WARN", detail)

    def _emit_error(self, check_name: str, message: str, detail: str = "", record_detail: str = "") -> None:
        self._record("ERROR", check_name, message, record_detail or detail)
        self._emit(check_name, "ERROR", detail)

    def _check_raw_file_existence_and_loads(self) -> None:
        raw_dir = Path(self.paths["raw_month_dir"])
        sources = self.config.get("download_sources", {})

        # Build a map: dataset_key -> [dest_filename, ...] for enabled sources.
        # Falls back to the legacy single-file path key when no multi-source
        # entries are configured.
        dataset_source_files: dict[str, list[str]] = {k: [] for k in self._enabled_datasets}
        for src_key, src_val in sources.items():
            if not src_val.get("enabled"):
                continue
            dest = src_val.get("dest_filename", "")
            if not dest:
                continue
            sk = src_key.lower()
            if "revenue" in sk and "revenue" in self._enabled_datasets:
                dataset_source_files.setdefault("revenue", []).append(dest)
            if ("backlog" in sk) and "order_backlog" in self._enabled_datasets:
                dataset_source_files.setdefault("order_backlog", []).append(dest)
            if (sk.startswith("gl") or "gl_" in sk) and "gl" in self._enabled_datasets:
                dataset_source_files.setdefault("gl", []).append(dest)

        for dataset_name in self._enabled_datasets:
            spec = RAW_SPECS[dataset_name]
            filenames = dataset_source_files.get(dataset_name, [])
            check_name = spec["label"]

            # Legacy fallback: no multi-source entries → use the config path key
            if not filenames:
                path = Path(self.paths.get(spec["path_key"], ""))
                if not path.exists():
                    message = (
                        f"{path.name} is missing. Run promote to copy it into "
                        f"{path.parent.as_posix()}."
                    )
                    self._emit_error(check_name, message, "missing file", message)
                    continue
                try:
                    frame = pd.read_excel(path)
                except Exception as exc:
                    self._emit_error(check_name, f"Failed to load {path.name}: {exc}", "unreadable")
                    continue
                self.raw_frames[dataset_name] = frame
                self.row_counts[dataset_name] = len(frame)
                self._emit_pass(check_name, f"{len(frame)} rows")
                continue

            # Multi-source: check each promoted file, load and concatenate
            frames: list[pd.DataFrame] = []
            missing: list[str] = []
            for fname in filenames:
                fpath = raw_dir / fname
                if not fpath.exists():
                    missing.append(fname)
                    continue
                try:
                    frames.append(pd.read_excel(fpath))
                except Exception as exc:
                    self._emit_error(check_name, f"Failed to load {fname}: {exc}", "unreadable")

            if missing:
                message = (
                    f"{len(missing)} source file(s) missing in {raw_dir.as_posix()}: "
                    f"{', '.join(missing)}. Run promote or download the missing files."
                )
                self._emit_error(check_name, message, f"missing {len(missing)} file(s)", message)
                continue

            if not frames:
                continue

            combined = pd.concat(frames, ignore_index=True)
            self.raw_frames[dataset_name] = combined
            self.row_counts[dataset_name] = len(combined)
            src_detail = f"{len(combined)} rows ({len(frames)} file(s))"
            self._emit_pass(check_name, src_detail)

    def _check_raw_columns(self) -> None:
        for dataset_name, spec in RAW_SPECS.items():
            frame = self.raw_frames.get(dataset_name)
            if frame is None:
                continue

            check_name = f"{spec['label']} columns"
            actual = list(frame.columns)
            expected = spec["expected_columns"]
            if actual == expected:
                self._emit_pass(check_name, f"{len(actual)} columns")
                continue

            missing = [column for column in expected if column not in actual]
            unexpected = [column for column in actual if column not in expected]
            detail_parts: list[str] = []
            if missing:
                detail_parts.append(f"missing: {', '.join(missing)}")
            if unexpected:
                detail_parts.append(f"unexpected: {', '.join(unexpected)}")
            if not detail_parts:
                detail_parts.append("column order mismatch")

            message = f"{spec['label']} columns do not match the required schema. {'; '.join(detail_parts)}."
            self._emit_error(check_name, message, "schema mismatch", message)

    def _check_row_count_minimums(self) -> None:
        for dataset_name, spec in RAW_SPECS.items():
            frame = self.raw_frames.get(dataset_name)
            if frame is None:
                continue

            minimum = _get_threshold(self.thresholds, spec["threshold_keys"])
            if minimum is None:
                minimum = 0

            check_name = f"{spec['label']} row count"
            row_count = len(frame)
            if row_count >= minimum:
                self._emit_pass(check_name, f"{row_count} rows")
                continue

            message = f"{spec['label']} has {row_count} rows, below the minimum threshold of {minimum}."
            self._emit_error(check_name, message, f"{row_count} < {minimum}", message)

    def _check_nulls(self) -> None:
        for dataset_name, spec in RAW_SPECS.items():
            frame = self.raw_frames.get(dataset_name)
            if frame is None or not _has_columns(frame, spec["null_columns"]):
                continue

            check_name = f"{spec['label']} required fields"
            null_counts = {
                column: int(frame[column].isna().sum())
                for column in spec["null_columns"]
                if int(frame[column].isna().sum()) > 0
            }
            if not null_counts:
                self._emit_pass(check_name)
                continue

            detail = ", ".join(f"{column}={count}" for column, count in null_counts.items())
            message = f"{spec['label']} contains nulls in required fields: {detail}."
            self._emit_error(check_name, message, "nulls found", message)

    def _check_value_ranges(self) -> None:
        for dataset_name, spec in RAW_SPECS.items():
            frame = self.raw_frames.get(dataset_name)
            if frame is None:
                continue

            for column, message in spec["value_checks"]:
                if column not in frame.columns:
                    continue
                check_name = f"{spec['label']} {column}"
                numeric = pd.to_numeric(frame[column], errors="coerce")
                negative_count = int((numeric < 0).fillna(False).sum())
                if negative_count == 0:
                    self._emit_pass(check_name)
                    continue

                full_message = f"{message} Found {negative_count} negative row(s)."
                self._emit_error(check_name, full_message, f"{negative_count} negatives", full_message)

        gl_frame = self.raw_frames.get("gl")
        if gl_frame is not None and _has_columns(gl_frame, ["debit", "credit"]):
            check_name = "gl_transactions.xlsx debit/credit overlap"
            debit = pd.to_numeric(gl_frame["debit"], errors="coerce").fillna(0)
            credit = pd.to_numeric(gl_frame["credit"], errors="coerce").fillna(0)
            overlap_count = int(((debit > 0) & (credit > 0)).sum())
            if overlap_count == 0:
                self._emit_pass(check_name)
            else:
                message = (
                    "GL rows should not have both debit and credit populated. "
                    f"Found {overlap_count} overlapping row(s)."
                )
                self._emit_warn(check_name, message, f"{overlap_count} overlaps", message)

    def _check_dates(self) -> None:
        for dataset_name, spec in RAW_SPECS.items():
            frame = self.raw_frames.get(dataset_name)
            if frame is None:
                continue

            for column, enforce_month in spec["date_columns"]:
                if column not in frame.columns:
                    continue

                check_name = f"{spec['label']} {column} dates"
                series = frame[column]
                parsed = pd.to_datetime(series, errors="coerce")
                non_null = series.notna()
                invalid_count = int((non_null & parsed.isna()).sum())

                warnings: list[str] = []
                if invalid_count > 0:
                    warnings.append(f"{invalid_count} unparseable")

                if enforce_month:
                    valid_mask = non_null & parsed.notna()
                    valid_count = int(valid_mask.sum())
                    outside_count = int(((parsed < self.month_start) | (parsed > self.month_end)).fillna(False).sum())
                    if valid_count > 0 and (outside_count / valid_count) > 0.05:
                        warnings.append(f"{outside_count} outside {self.month}")

                if not warnings:
                    self._emit_pass(check_name)
                    continue

                detail = ", ".join(warnings)
                message = f"{spec['label']} has date issues in {column}: {detail}."
                self._emit_warn(check_name, message, detail, message)

    def _check_mapping_snapshot_and_loads(self) -> None:
        snapshot_dir = Path(self.paths["snapshot_dir"])
        check_name = "mapping snapshot"
        if not snapshot_dir.exists():
            message = (
                f"Mapping snapshot directory is missing: {snapshot_dir.as_posix()}. "
                "Run promote to capture current mappings for this month."
            )
            self._emit_error(check_name, message, "snapshot missing", message)
            return

        missing_files: list[str] = []
        for mapping_name, spec in MAPPING_SPECS.items():
            mapping_path = snapshot_dir / spec["filename"]
            if not mapping_path.exists():
                missing_files.append(spec["filename"])
                continue
            try:
                frame = pd.read_excel(mapping_path)
            except Exception as exc:  # pragma: no cover - defensive around engine/parser failures
                message = f"Failed to load {mapping_path.name}: {exc}"
                self._emit_error(check_name, message, mapping_path.name, message)
                continue

            self.mapping_frames[mapping_name] = frame
            self.row_counts[mapping_name] = len(frame)

        if missing_files:
            # Missing mapping files are warnings during development — the pipeline
            # continues without them (referential integrity checks are skipped for
            # any mapping whose frame is None).
            message = (
                f"Mapping snapshot is incomplete ({len(missing_files)} file(s) missing: "
                f"{', '.join(missing_files)}). Checks that depend on these mappings will be skipped."
            )
            self._emit_warn(check_name, message, f"missing {len(missing_files)} file(s)", message)

        if not self.mapping_frames:
            message = "No mapping files could be loaded from the snapshot."
            self._emit_error(check_name, message, "no mappings", message)
            return

        total_rows = sum(len(frame) for frame in self.mapping_frames.values())
        loaded = len(self.mapping_frames)
        self._emit_pass(check_name, f"{loaded} file(s), {total_rows} rows") if not missing_files else None

    def _check_mapping_columns(self) -> None:
        for mapping_name, spec in MAPPING_SPECS.items():
            frame = self.mapping_frames.get(mapping_name)
            if frame is None:
                continue

            check_name = f"{spec['filename']} columns"
            actual = list(frame.columns)
            expected = spec["expected_columns"]
            missing = [column for column in expected if column not in actual]
            if missing:
                message = f"{spec['filename']} is missing required columns: {', '.join(missing)}."
                self._emit_error(check_name, message, "schema mismatch", message)
            else:
                self._emit_pass(check_name, f"{len(actual)} columns")

    def _check_mapping_duplicates(self) -> None:
        for mapping_name, spec in MAPPING_SPECS.items():
            frame = self.mapping_frames.get(mapping_name)
            code_column = spec["code_column"]
            if frame is None or code_column not in frame.columns:
                continue

            check_name = f"{spec['filename']} duplicates"
            duplicates = (
                frame[code_column]
                .dropna()
                .astype(str)
                .str.strip()
            )
            duplicate_mask = duplicates.duplicated(keep=False)
            duplicate_values = sorted(value for value in duplicates[duplicate_mask].unique() if value)
            if not duplicate_values:
                self._emit_pass(check_name)
                continue

            examples = ", ".join(duplicate_values[:5])
            message = f"{spec['filename']} contains duplicate {code_column} values: {examples}."
            self._emit_error(check_name, message, f"{len(duplicate_values)} duplicates", message)

    def _check_referential_integrity(self) -> None:
        for dataset_name, spec in RAW_SPECS.items():
            frame = self.raw_frames.get(dataset_name)
            if frame is None:
                continue

            for column, mapping_name in spec["mapping_columns"].items():
                mapping_spec = MAPPING_SPECS[mapping_name]
                mapping_frame = self.mapping_frames.get(mapping_name)
                code_column = mapping_spec["code_column"]
                if mapping_frame is None or column not in frame.columns or code_column not in mapping_frame.columns:
                    continue

                check_name = f"{spec['label']} {column} mapping"
                observed = _normalized_code_series(frame[column])
                allowed = set(_normalized_code_series(mapping_frame[code_column]))
                unknown = sorted(value for value in observed.unique() if value and value not in allowed)
                if not unknown:
                    self._emit_pass(check_name)
                    continue

                mapping_path = Path("mappings/current") / mapping_spec["filename"]
                examples = ", ".join(unknown[:5])
                message = (
                    f"Found {len(unknown)} unknown {column} value(s); examples: {examples}. "
                    f"Add these codes to {mapping_path.as_posix()}"
                )
                self._emit_warn(check_name, message, f"{len(unknown)} unknown", message)

    def _check_misship_unresolved_invoices(self) -> None:
        """Check that every active row in the misship master ledger resolves to
        an invoice in some month's curated revenue (mart_sqldb_original).

        Unresolved invoices typically mean a typo in the uploaded xlsx or that
        the source month for that invoice hasn't been loaded yet.  Reported as
        a WARN so the pipeline keeps running while the user addresses them.

        # TODO(misship-validation): the broader validation pass (see
        # misship_service.py header) should also cover:
        #   * multi-domain ambiguity when DOMAIN is blank in an upload
        #   * amount mismatch between upload and revenue table
        #   * duplicate invoice+domain across months (latest-wins warn)
        #   * malformed YYYY-MM in any month column
        """
        check_name = "MisShip unresolved invoices"
        try:
            from src.ui.services.misship_service import (
                MASTER_PARQUET_RELPATH,
                load_master_ledger,
            )
        except Exception as exc:
            self._emit_warn(check_name, f"misship_service import failed: {exc}", "skipped")
            return

        misship_cfg = self.config.get("misship", {}) or {}
        master_path = Path(misship_cfg.get(
            "ledger_path",
            str(Path("data") / "curated" / "misship_ledger.parquet"),
        ))
        rows = load_master_ledger(master_path)
        if not rows:
            self._emit_pass(check_name, "no entries")
            return

        # Use the same parquet discovery the misship page uses — keeps both
        # surfaces consistent about what "available revenue" means.
        try:
            from src.ui.pages.misship import _build_revenue_lookup
            lookup, _months = _build_revenue_lookup(self.config)
        except Exception as exc:
            self._emit_warn(check_name, f"revenue lookup unavailable: {exc}", "skipped")
            return

        unresolved: list[str] = []
        first_lookup_error: Exception | None = None
        for r in rows:
            inv = str(r.get("invoice_number", "")).strip().upper()
            dom = str(r.get("domain", "") or "").strip().upper()
            orig = str(r.get("original_inv_yyyymm", "")).strip()
            if not inv or not orig:
                continue
            try:
                match = lookup(inv, dom, orig)
            except Exception as exc:
                # Schema mismatch / broken parquet — surface as a real warning
                # instead of silently treating every row as unresolved.
                if first_lookup_error is None:
                    first_lookup_error = exc
                continue
            if match is None:
                unresolved.append(f"{inv} (domain={dom or 'any'}, orig={orig})")

        if first_lookup_error is not None:
            self._emit_warn(
                check_name,
                f"revenue lookup raised {type(first_lookup_error).__name__}: "
                f"{first_lookup_error}",
                "lookup broken",
            )
            return

        if not unresolved:
            self._emit_pass(check_name, f"{len(rows)} rows OK")
            return

        examples = "; ".join(unresolved[:5])
        message = (
            f"{len(unresolved)} misship invoice(s) not found in any revenue table. "
            f"Examples: {examples}. Fix the uploaded misship.xlsx for the affected "
            f"source month(s) and re-promote."
        )
        self._emit_warn(check_name, message, f"{len(unresolved)} unresolved", message)

    def _print_summary(self, report: ValidationReport) -> None:
        status_color = Fore.GREEN if report.passed else Fore.RED
        print(
            status_color
            + f"Validation complete: {report.checks_run} checks, {len(report.errors)} errors, {len(report.warnings)} warnings"
        )


def _normalized_code_series(series: pd.Series) -> pd.Series:
    return series.dropna().astype(str).str.strip()


def _has_columns(frame: pd.DataFrame, columns: list[str]) -> bool:
    return all(column in frame.columns for column in columns)


def _require_month(value: str) -> str:
    try:
        parsed = datetime.strptime(value, "%Y-%m")
    except ValueError as exc:
        raise ValueError("Month must use YYYY-MM format.") from exc
    return parsed.strftime("%Y-%m")


def _get_threshold(thresholds: dict, keys: tuple[str, ...]) -> int | float | None:
    for key in keys:
        if key in thresholds:
            return thresholds[key]
    return None


def _apply_month_to_config(config: dict, month: str) -> dict:
    month = _require_month(month)
    updated = dict(config)
    updated_paths = dict(config.get("paths", {}))
    updated["month"] = month

    year, month_number = month.split("-")
    raw_root = Path(updated_paths["raw_root"])
    raw_temp_root = Path(updated_paths["raw_temp_root"])
    finalized_root = Path(updated_paths["finalized_root"])
    snapshot_root = Path(updated_paths["snapshot_dir"]).parent.parent
    curated_root = Path(updated_paths["curated_root"])
    readable_root = Path(updated_paths["curated_readable_root"])
    output_root = Path(updated_paths["output_root"])
    run_version = updated["run_version"]

    updated_paths.update(
        {
            "raw_temp_month_dir": str(raw_temp_root / year / month_number),
            "raw_month_dir": str(raw_root / year / month_number),
            "finalized_month_dir": str(finalized_root / year / month_number),
            "snapshot_dir": str(snapshot_root / year / month_number),
            "curated_version_dir": str(curated_root / year / month_number / f"v{run_version}"),
            "readable_version_dir": str(readable_root / year / month_number / f"v{run_version}"),
            "output_version_dir": str(output_root / year / month_number / f"v{run_version}"),
            "log_path": str(Path("logs") / year / month_number / f"v{run_version}_run.log"),
            "raw_revenue_path": str(raw_root / year / month_number / updated_paths["revenue_filename"]),
            "raw_backlog_path": str(raw_root / year / month_number / updated_paths["backlog_filename"]),
            "raw_gl_path": str(raw_root / year / month_number / updated_paths["gl_filename"]),
        }
    )

    updated["paths"] = updated_paths
    return updated


def run_validation(month: str, config: dict) -> ValidationReport:
    runner = ValidationRunner(month=month, config=_apply_month_to_config(config, month))
    return runner.run()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate monthly source and mapping workbooks.")
    parser.add_argument("--month", required=True, help="Target reporting month in YYYY-MM format.")
    args = parser.parse_args(argv)

    try:
        config = load_settings()
        run_validation(args.month, config)
    except ValidationFailedError:
        return 1
    except (ConfigError, ValueError) as exc:
        print(Fore.RED + str(exc))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())