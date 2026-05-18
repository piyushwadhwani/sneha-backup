"""
In-memory raw data preparation for the warehouse load pipeline.

Database-transformation initiative (Phase 2)
--------------------------------------------
Previously this module wrote normalised parquet under data/prepared/YYYY/MM/.
The folder is dead.  prepare() now returns a dict of polars DataFrames that
load_period() registers as temp views inside the DuckDB warehouse connection
and SQLs against directly.

Public API
----------
prepare(period: str, config) -> dict[str, polars.DataFrame] with keys:
    'revenue'    — concatenated QAD revenue across all enabled domains,
                   columns snake_cased, with domain stamped per source file.
    'backlog'    — concatenated backlog across enabled domains, snake_cased.
    'gl'         — concatenated trial balance / GL across enabled domains,
                   mapped to fact_gl shape (date, account_code, description,
                   debit, credit, reference, period, journal_type).
    'misship'    — single misship.xlsx for the period (empty DF if missing).
    'item_cost'  — concatenated ITEMCOST data across enabled domains.

'misship' and 'item_cost' may be empty DataFrames if no files are present.
None of these are written to disk.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import polars as pl

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Column normalisation
# ---------------------------------------------------------------------------

def _sanitize_col(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", str(name).strip().lower())
    s = re.sub(r"_+", "_", s).strip("_")
    if not s:
        s = "col"
    if s[0].isdigit():
        s = f"col_{s}"
    return s


def _normalise_columns(df: pl.DataFrame) -> pl.DataFrame:
    """Snake-case columns and strip whitespace from all string cells."""
    rename_map: dict[str, str] = {}
    seen: dict[str, int] = {}
    for col in df.columns:
        base = _sanitize_col(col)
        idx = seen.get(base, 0)
        alias = base if idx == 0 else f"{base}_{idx + 1}"
        seen[base] = idx + 1
        rename_map[col] = alias
    if rename_map:
        df = df.rename(rename_map)
    # Strip whitespace from string cells
    string_cols = [c for c, dt in zip(df.columns, df.dtypes) if dt == pl.Utf8]
    if string_cols:
        df = df.with_columns([pl.col(c).str.strip_chars() for c in string_cols])
    return df


# ---------------------------------------------------------------------------
# Source resolution
# ---------------------------------------------------------------------------

_DOMAIN_TAGS = ("HSIOCAN", "HSIOUSA", "HSIOCHN", "HSIOCFC", "HSIOVTNM", "HSIOIN")


def _infer_source_domain(source_key: str, dest_filename: str) -> str:
    combined = (source_key + " " + dest_filename).upper()
    for tag in _DOMAIN_TAGS:
        if tag in combined:
            return tag
    return ""


def _report_type_for_source(source_key: str, source_cfg: dict[str, Any]) -> str | None:
    options = source_cfg.get("options") or {}
    report_type = str(options.get("report_type", "")).strip().lower()
    aliases = {
        "revenue": "revenue",
        "backlog": "backlog",
        "order_backlog": "backlog",
        "gl": "gl",
        "gl_transactions": "gl",
        "trial_balance": "gl",
        "trialbalance": "gl",
        "item_cost": "item_cost",
        "itemcost": "item_cost",
        "misship": "misship",
    }
    if report_type in aliases:
        return aliases[report_type]

    key = source_key.lower()
    if "revenue" in key:
        return "revenue"
    if "backlog" in key or "order_backlog" in key:
        return "backlog"
    if "trial" in key or key.startswith("gl") or "gl_transactions" in key:
        return "gl"
    if "itemcost" in key or "item_cost" in key:
        return "item_cost"
    if "misship" in key:
        return "misship"
    return None


def _enabled_sources_by_type(config: dict, raw_dir: Path) -> dict[str, list[tuple[str, str, Path]]]:
    """Return {report_type: [(source_key, source_domain, path), ...]}."""
    grouped: dict[str, list[tuple[str, str, Path]]] = {
        "revenue": [],
        "backlog": [],
        "gl": [],
        "item_cost": [],
        "misship": [],
    }
    sources = config.get("download_sources") or {}
    for source_key, source_cfg in sources.items():
        if not source_cfg.get("enabled"):
            continue
        dest_filename = source_cfg.get("dest_filename")
        if not dest_filename:
            continue
        rt = _report_type_for_source(source_key, source_cfg)
        if rt not in grouped:
            continue
        domain = _infer_source_domain(source_key, str(dest_filename))
        grouped[rt].append((source_key, domain, raw_dir / str(dest_filename)))
    return grouped


# ---------------------------------------------------------------------------
# Readers
# ---------------------------------------------------------------------------

def _read_excel(path: Path, sheet: str | None = None) -> pl.DataFrame:
    """Read an xlsx with the configured data sheet, falling back to the first sheet."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return pl.read_csv(path)
    if suffix in {".xlsx", ".xls"}:
        if sheet:
            try:
                return pl.read_excel(path, sheet_name=sheet)
            except Exception:
                pass
        return pl.read_excel(path, sheet_id=1)
    raise ValueError(f"Unsupported file format: {path}")


def _concat_domain_files(
    files: list[tuple[str, str, Path]],
    sheet: str | None,
    stamp_domain: bool,
) -> pl.DataFrame:
    frames: list[pl.DataFrame] = []
    for source_key, domain, path in files:
        if not path.exists():
            logger.warning("Source file not present, skipping: %s", path)
            continue
        df = _read_excel(path, sheet=sheet)
        df = _normalise_columns(df)
        if stamp_domain:
            df = df.with_columns([
                pl.lit(source_key).alias("source_key"),
                pl.lit(path.name).alias("source_file"),
                pl.lit(domain).alias("source_domain"),
            ])
            if "domain" not in df.columns:
                df = df.with_columns(pl.lit(domain).alias("domain"))
            else:
                # Fill blanks/nulls in domain with source_domain
                df = df.with_columns(
                    pl.when(
                        pl.col("domain").is_null()
                        | (pl.col("domain").cast(pl.Utf8).str.strip_chars() == "")
                    )
                    .then(pl.lit(domain))
                    .otherwise(pl.col("domain"))
                    .alias("domain")
                )
        frames.append(df)
    if not frames:
        return pl.DataFrame()
    return pl.concat(frames, how="diagonal_relaxed")


# ---------------------------------------------------------------------------
# Per-domain transforms (Trial Balance → fact_gl shape)
# ---------------------------------------------------------------------------

_GL_SCHEMA = {
    "date":         pl.Date,
    "account_code": pl.Utf8,
    "description":  pl.Utf8,
    "debit":        pl.Float64,
    "credit":       pl.Float64,
    "reference":    pl.Utf8,
    "period":       pl.Utf8,
    "journal_type": pl.Utf8,
}


def _trial_balance_to_gl(df: pl.DataFrame) -> pl.DataFrame:
    """Map a normalised trial-balance DataFrame to fact_gl shape.

    Trial balance columns (snake_cased): gl_account, gl_description, project,
    cost_center_code, cost_center_description, intercompany_code,
    bc_opening_balance, bc_period_debit, bc_period_credit, bc_balance, gl_type,
    tc_opening_balance, tc_period_debit, tc_balance, daybook_type.

    Target fact_gl columns: date, account_code, description, debit, credit,
    reference, period, journal_type.
    """
    if df.is_empty():
        return pl.DataFrame(schema=_GL_SCHEMA)

    def _str_col(name: str) -> pl.Expr:
        if name in df.columns:
            return pl.col(name).cast(pl.Utf8).fill_null("").str.strip_chars()
        return pl.lit("").cast(pl.Utf8)

    def _num_col(name: str) -> pl.Expr:
        if name in df.columns:
            return pl.col(name).cast(pl.Float64, strict=False)
        return pl.lit(None, dtype=pl.Float64)

    exprs = [
        pl.lit(None).cast(pl.Date).alias("date"),
        _str_col("gl_account").alias("account_code"),
        _str_col("gl_description").alias("description"),
        _num_col("bc_period_debit").alias("debit"),
        _num_col("bc_period_credit").alias("credit"),
        # reference: blend project + cost_center_code so neither field is lost
        (_str_col("project") + pl.lit("|") + _str_col("cost_center_code"))
            .str.strip_chars("|").alias("reference"),
        pl.lit("").cast(pl.Utf8).alias("period"),
        _str_col("daybook_type").alias("journal_type"),
    ]
    if "source_domain" in df.columns:
        exprs.append(pl.col("source_domain").cast(pl.Utf8).alias("source_domain"))
    if "source_file" in df.columns:
        exprs.append(pl.col("source_file").cast(pl.Utf8).alias("source_file"))

    out = df.select(exprs)
    # Drop entirely blank rows: account_code != "" OR debit/credit not null
    mask = (
        (pl.col("account_code").str.strip_chars() != "")
        | pl.col("debit").is_not_null()
        | pl.col("credit").is_not_null()
    )
    return out.filter(mask)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def prepare(period: str, config) -> dict[str, pl.DataFrame]:
    """Prepare normalised in-memory DataFrames for the given report_period.

    Args:
        period: 'YYYY-MM' reporting period.
        config: PipelineConfig instance (or legacy dict).

    Returns:
        Dict with keys 'revenue', 'backlog', 'gl', 'misship', 'item_cost'.
        Each is a polars DataFrame.  Empty DataFrames are returned when no
        sources are present for a given type — never None.
    """
    # Support both PipelineConfig and legacy dict
    if hasattr(config, "to_dict"):
        cfg_dict = config.to_dict()
    else:
        cfg_dict = config

    paths = cfg_dict.get("paths", {})
    raw_dir = Path(paths.get("raw_month_dir", ""))
    if not raw_dir.is_dir():
        # Derive from raw_root + period
        raw_root = Path(paths.get("raw_root", "data/raw"))
        year, month = period.split("-")
        raw_dir = raw_root / year / month

    transform_cfg = cfg_dict.get("transform", {})
    sheet = str(transform_cfg.get("excel_data_sheet", "Sheet1")) or None

    grouped = _enabled_sources_by_type(cfg_dict, raw_dir)

    logger.info(
        "prepare(%s): raw_dir=%s; sources by type: %s",
        period, raw_dir,
        {k: len(v) for k, v in grouped.items()},
    )

    # ---- revenue (stamp domain) ----
    revenue_df = _concat_domain_files(grouped["revenue"], sheet=sheet, stamp_domain=True)

    # ---- backlog (stamp domain so we can split by domain downstream) ----
    backlog_df = _concat_domain_files(grouped["backlog"], sheet=sheet, stamp_domain=True)

    # ---- item_cost (stamp domain for ITEMCOST FX joins) ----
    item_cost_df = _concat_domain_files(grouped["item_cost"], sheet=sheet, stamp_domain=True)

    # ---- gl (trial balance → fact_gl shape) ----
    gl_raw = _concat_domain_files(grouped["gl"], sheet=sheet, stamp_domain=True)
    gl_df = _trial_balance_to_gl(gl_raw)

    # ---- misship (single file under raw_dir) ----
    misship_path = raw_dir / "misship.xlsx"
    if misship_path.exists():
        misship_df = _normalise_columns(_read_excel(misship_path, sheet=sheet))
    else:
        misship_df = pl.DataFrame()

    return {
        "revenue":   revenue_df,
        "backlog":   backlog_df,
        "gl":        gl_df,
        "misship":   misship_df,
        "item_cost": item_cost_df,
    }


# ---------------------------------------------------------------------------
# CLI for quick smoke-testing (not invoked by the load pipeline)
# ---------------------------------------------------------------------------

def main() -> None:
    import argparse
    from src.config import load_config

    parser = argparse.ArgumentParser(description="Prepare raw inputs (in-memory smoke test)")
    parser.add_argument("period", help="YYYY-MM")
    parser.add_argument("--config", default="config/settings.xlsx")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)-8s  %(message)s")
    cfg = load_config(args.config, report_month=args.period)
    out = prepare(args.period, cfg)
    for name, df in out.items():
        print(f"{name:<10s} rows={df.height:>8,d} cols={len(df.columns)}")


if __name__ == "__main__":
    main()
