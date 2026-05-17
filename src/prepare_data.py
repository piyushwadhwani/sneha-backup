"""
In-memory raw data preparation for the warehouse load pipeline.

Database-transformation initiative (Phase 2)
--------------------------------------------
Previously this module wrote normalised parquet under data/prepared/YYYY/MM/.
The folder is dead.  prepare() now returns a dict of pandas DataFrames that
load_period() registers as temp views inside the DuckDB warehouse connection
and SQLs against directly.

Public API
----------
prepare(period: str, config) -> dict[str, pandas.DataFrame] with keys:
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

import pandas as pd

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


def _normalise_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Snake-case columns and strip whitespace from all string cells."""
    rename_map: dict[str, str] = {}
    seen: dict[str, int] = {}
    for col in df.columns:
        base = _sanitize_col(col)
        idx = seen.get(base, 0)
        alias = base if idx == 0 else f"{base}_{idx + 1}"
        seen[base] = idx + 1
        rename_map[col] = alias
    df = df.rename(columns=rename_map)
    for col in df.columns:
        if df[col].dtype == object:
            df[col] = df[col].map(lambda v: v.strip() if isinstance(v, str) else v)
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

def _read_excel(path: Path, sheet: str | None = None) -> pd.DataFrame:
    """Read an xlsx with the configured data sheet, falling back to the first sheet."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return pd.read_csv(path)
    if suffix in {".xlsx", ".xls"}:
        try:
            if sheet:
                return pd.read_excel(path, sheet_name=sheet)
        except Exception:
            pass
        return pd.read_excel(path, sheet_name=0)
    raise ValueError(f"Unsupported file format: {path}")


def _concat_domain_files(
    files: list[tuple[str, str, Path]],
    sheet: str | None,
    stamp_domain: bool,
) -> pd.DataFrame:
    frames: list[pd.DataFrame] = []
    for source_key, domain, path in files:
        if not path.exists():
            logger.warning("Source file not present, skipping: %s", path)
            continue
        df = _read_excel(path, sheet=sheet)
        df = _normalise_columns(df)
        if stamp_domain:
            df["source_key"] = source_key
            df["source_file"] = path.name
            df["source_domain"] = domain
            if "domain" not in df.columns:
                df["domain"] = domain
            else:
                # fill blanks with source_domain
                df["domain"] = df["domain"].where(
                    df["domain"].notna() & (df["domain"].astype(str).str.strip() != ""),
                    domain,
                )
        frames.append(df)
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True, sort=False)


# ---------------------------------------------------------------------------
# Per-domain transforms (Trial Balance → fact_gl shape)
# ---------------------------------------------------------------------------

def _trial_balance_to_gl(df: pd.DataFrame) -> pd.DataFrame:
    """Map a normalised trial-balance DataFrame to fact_gl shape.

    Trial balance columns (snake_cased): gl_account, gl_description, project,
    cost_center_code, cost_center_description, intercompany_code,
    bc_opening_balance, bc_period_debit, bc_period_credit, bc_balance, gl_type,
    tc_opening_balance, tc_period_debit, tc_balance, daybook_type.

    Target fact_gl columns: date, account_code, description, debit, credit,
    reference, period, journal_type.
    """
    if df.empty:
        return pd.DataFrame(columns=[
            "date", "account_code", "description", "debit", "credit",
            "reference", "period", "journal_type",
        ])

    out = pd.DataFrame()
    out["date"] = pd.NaT  # no per-row date in trial balance
    out["account_code"] = df.get("gl_account", "").astype(str).str.strip()
    out["description"] = df.get("gl_description", "").astype(str).str.strip()
    out["debit"] = pd.to_numeric(df.get("bc_period_debit"), errors="coerce")
    out["credit"] = pd.to_numeric(df.get("bc_period_credit"), errors="coerce")
    # Reference: blend project + cost_center_code so neither field is lost
    proj = df.get("project", pd.Series([""] * len(df))).fillna("").astype(str)
    cc = df.get("cost_center_code", pd.Series([""] * len(df))).fillna("").astype(str)
    out["reference"] = (proj + "|" + cc).str.strip("|")
    out["period"] = ""  # filled with report_period at load time
    out["journal_type"] = df.get("daybook_type", "").astype(str).str.strip()
    # Provenance — preserved if present (added by stamp_domain)
    if "source_domain" in df.columns:
        out["source_domain"] = df["source_domain"].astype(str)
    if "source_file" in df.columns:
        out["source_file"] = df["source_file"].astype(str)
    # Drop entirely blank rows
    mask = (out["account_code"].astype(str).str.strip() != "") | out["debit"].notna() | out["credit"].notna()
    return out[mask].reset_index(drop=True)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def prepare(period: str, config) -> dict[str, pd.DataFrame]:
    """Prepare normalised in-memory DataFrames for the given report_period.

    Args:
        period: 'YYYY-MM' reporting period.
        config: PipelineConfig instance (or legacy dict).

    Returns:
        Dict with keys 'revenue', 'backlog', 'gl', 'misship', 'item_cost'.
        Each is a pandas DataFrame.  Empty DataFrames are returned when no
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
        misship_df = pd.DataFrame()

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
        print(f"{name:<10s} rows={len(df):>8,d} cols={len(df.columns)}")


if __name__ == "__main__":
    main()
