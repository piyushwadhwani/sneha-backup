from __future__ import annotations

import logging
import time
from pathlib import Path

import pandas as pd

from anonymize.config import AnonymizationConfig
from anonymize.processors.base import BaseProcessor, ProcessResult
from anonymize.strategies.numeric_synth import CostSetNumericSynthesizer
from anonymize.strategies.text_masking import TextMaskingStrategy

_TEXT_COLUMNS = ["Cost Set", "Item", "Description 1", "Site"]
_NUMERIC_COLUMNS = [
    "Cost Total",
    "Material TL", "Labor TL", "Burden TL", "Overhead TL", "Subcontract TL",
    "Material LL", "Labor LL", "Burden LL", "Overhead LL", "Subcontract LL",
]
# Preserved as-is (not anonymized)
_PRESERVE_COLUMNS = ["Cost Set Type", "Cost Update"]


class CostSetProcessor(BaseProcessor):
    """Anonymizes cost-set data CSV/Excel files."""

    def __init__(self, config: AnonymizationConfig, logger: logging.Logger) -> None:
        super().__init__(config, logger)
        self._masker = TextMaskingStrategy(config.masking)
        self._numeric = CostSetNumericSynthesizer(config.numeric)

    def can_process(self, file_path: Path) -> bool:
        name = file_path.name.lower()
        return any(kw in name for kw in ["cost", "itemcost", "item_cost"])

    def process(self, source_file: Path, output_file: Path) -> ProcessResult:
        start = time.time()
        result = ProcessResult(status="failed", source_file=source_file, output_file=output_file)

        try:
            df = _read_file(source_file)
        except Exception as exc:
            result.errors.append(f"Read error: {exc}")
            result.duration_seconds = time.time() - start
            self._log_result(result)
            return result

        if df.empty:
            result.status = "skipped"
            result.warnings.append("File is empty.")
            result.duration_seconds = time.time() - start
            self._log_result(result)
            return result

        avail_text = [c for c in _TEXT_COLUMNS if c in df.columns]
        avail_num = [c for c in _NUMERIC_COLUMNS if c in df.columns]
        missing = [c for c in _TEXT_COLUMNS + _NUMERIC_COLUMNS if c not in df.columns]
        if missing:
            result.warnings.append(f"Missing columns (skipped): {missing}")

        try:
            df = df.copy()
            for col in avail_text:
                if col == "Cost Set":
                    df[col] = df[col].astype(str).apply(self._masker.mask_costset)
                elif col == "Item":
                    df[col] = df[col].astype(str).apply(self._masker.mask_item)
                elif col == "Site":
                    df[col] = df[col].astype(str).apply(self._masker.mask_location)
                else:
                    df[col] = df[col].astype(str).apply(
                        lambda v, c=col: self._masker.mask_generic(v, c.lower(), "DESC", 4)
                    )

            # Cast numeric columns to float before assignment
            for col in avail_num:
                df[col] = pd.to_numeric(df[col], errors="coerce").astype(float)

            for i, row_idx in enumerate(df.index):
                seed_parts = [str(df.at[row_idx, c]) for c in avail_text if c in df.columns]
                seed_key = "|".join(seed_parts) + f"|{i}"
                synth = self._numeric.synthesize_row(seed_key)
                for col in avail_num:
                    if col in synth:
                        df.at[row_idx, col] = synth[col]
        except Exception as exc:
            result.errors.append(f"Anonymization error: {exc}")
            result.duration_seconds = time.time() - start
            self._log_result(result)
            return result

        try:
            _write_file(df, output_file, source_file.suffix)
        except Exception as exc:
            result.errors.append(f"Write error: {exc}")
            result.duration_seconds = time.time() - start
            self._log_result(result)
            return result

        result.status = "success"
        result.rows_processed = len(df)
        result.columns_anonymized = avail_text + avail_num
        result.duration_seconds = time.time() - start
        self._log_result(result)
        return result


def _read_file(path: Path) -> pd.DataFrame:
    suffix = path.suffix.lower()
    if suffix in {".csv", ".txt"}:
        for enc in ["utf-8", "utf-8-sig", "latin-1", "cp1252"]:
            try:
                df = pd.read_csv(path, encoding=enc, dtype=object, keep_default_na=False)
                return df.fillna("")
            except UnicodeDecodeError:
                continue
            except pd.errors.EmptyDataError:
                return pd.DataFrame()
        raise ValueError(f"Could not decode {path} with any supported encoding.")
    if suffix in {".xlsx", ".xls"}:
        try:
            return pd.read_excel(path, dtype=object, keep_default_na=False).fillna("")
        except Exception:
            return pd.DataFrame()
    raise ValueError(f"Unsupported file format: {suffix}")


def _write_file(df: pd.DataFrame, path: Path, original_suffix: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    suffix = original_suffix.lower()
    if suffix in {".csv", ".txt"}:
        df.to_csv(path, index=False, encoding="utf-8-sig")
    elif suffix in {".xlsx", ".xls"}:
        df.to_excel(path, index=False)
    else:
        df.to_csv(path.with_suffix(".csv"), index=False, encoding="utf-8-sig")
