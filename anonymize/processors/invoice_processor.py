from __future__ import annotations

import logging
import time
from pathlib import Path

import pandas as pd

from anonymize.config import AnonymizationConfig
from anonymize.processors.base import BaseProcessor, ProcessResult
from anonymize.strategies.numeric_synth import InvoiceNumericSynthesizer
from anonymize.strategies.text_masking import TextMaskingStrategy

# Maps column name -> masking category
_TEXT_COLUMNS: dict[str, str] = {
    "EndCust": "customer",
    "Bill To": "customer",
    "Customer Name": "customer",
    "Customer PO": "order",
    "Sales Order": "order",
    "Invoice Number": "invoice",
    "ShipTo": "location",
    "ShipToCust": "customer",
    "Shipto Country": "location",
    "ShipTo City": "location",
    "User ID": "user",
    "Remarks": "remarks",
    "Customer Item": "item",
    "Item Number": "item",
    "PN_NoHyphen": "item",
    "EMT Supplier": "supplier",
    "EMT_SUPPLIER2": "supplier",
}

_NUMERIC_COLUMNS = [
    "Qty Invoiced",
    "Ext Inv Val(USD)",
    "Price(USD)",
    "Std Cost(USD)",
    "EXT GM(USD)",
    "Ext Inv Val(OriginalCurrency)",
    "Price(OriginalCurrency)",
    "Std Cost(OriginalCurrency)",
    "EXT GM(OriginalCurrency)",
]

# Columns used as seed key for deterministic numeric synthesis
_SEED_COLS = ["Sales Order", "Invoice Number", "Customer PO"]

# Columns that indicate sign of a row
_SIGN_COLS = ["Ext Inv Val(USD)", "Qty Invoiced"]


class InvoiceProcessor(BaseProcessor):
    """Anonymizes invoice and order data CSV/Excel files."""

    def __init__(self, config: AnonymizationConfig, logger: logging.Logger) -> None:
        super().__init__(config, logger)
        self._masker = TextMaskingStrategy(config.masking)
        self._numeric = InvoiceNumericSynthesizer(config.numeric)

    def can_process(self, file_path: Path) -> bool:
        name = file_path.name.lower()
        return any(kw in name for kw in ["invoice", "revenue", "order"])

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
        missing = [c for c in list(_TEXT_COLUMNS) + _NUMERIC_COLUMNS if c not in df.columns]
        if missing:
            result.warnings.append(f"Missing columns (skipped): {missing}")

        try:
            df = self._anonymize_text(df, avail_text)
            df = self._anonymize_numeric(df, avail_num)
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

    def _anonymize_text(self, df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
        df = df.copy()
        for col in cols:
            category = _TEXT_COLUMNS[col]
            df[col] = df[col].astype(str).apply(lambda v, cat=category: self._mask(cat, v))
        return df

    def _mask(self, category: str, value: str) -> str:
        if category == "customer":
            return self._masker.mask_customer(value)
        if category == "user":
            return self._masker.mask_user(value)
        if category == "invoice":
            return self._masker.mask_invoice(value)
        if category == "order":
            return self._masker.mask_order(value)
        if category == "item":
            return self._masker.mask_item(value)
        if category == "location":
            return self._masker.mask_location(value)
        if category == "supplier":
            return self._masker.mask_generic(value, "supplier", "SUPPLIER", 4)
        if category == "remarks":
            return ""
        return self._masker.mask_generic(value, category, category.upper()[:6], 4)

    def _anonymize_numeric(self, df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
        if not cols:
            return df
        df = df.copy()
        # Cast numeric columns to float so assignment of float/int values works
        for col in cols:
            df[col] = pd.to_numeric(df[col], errors="coerce").astype(float)

        seed_cols_present = [c for c in _SEED_COLS if c in df.columns]
        sign_col = next((c for c in _SIGN_COLS if c in df.columns), None)

        for i, row_idx in enumerate(df.index):
            if seed_cols_present:
                seed_key = "|".join(str(df.at[row_idx, c]) for c in seed_cols_present) + f"|{i}"
            else:
                seed_key = f"row_{i}"

            is_negative = False
            if sign_col:
                try:
                    is_negative = float(df.at[row_idx, sign_col]) < 0
                except (ValueError, TypeError):
                    pass

            synth = self._numeric.synthesize_row(seed_key, is_negative=is_negative)
            for col in cols:
                if col in synth:
                    df.at[row_idx, col] = synth[col]

        return df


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
