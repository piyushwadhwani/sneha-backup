"""
Polars-based preparation layer.

Converts raw source files and mapping workbooks to normalised Parquet under:
    data/prepared/YYYY/MM/

Raw inputs are resolved strictly from enabled entries in settings.xlsx
(config['download_sources']). No hardcoded raw filenames are used.
"""
from __future__ import annotations

import logging
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from src.config_loader import load_settings
else:
    from .config_loader import load_settings

logger = logging.getLogger(__name__)


@dataclass
class PrepareResult:
    prepared_dir: str
    files_written: dict[str, str] = field(default_factory=dict)
    files_skipped: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


@dataclass
class _RawSourceInfo:
    path: Path
    source_key: str
    source_file: str
    source_domain: str


def _import_polars():
    try:
        import polars as pl
        return pl
    except ImportError as exc:
        raise ImportError(
            "Polars is required for prepare_data. Install with: pip install -r requirements.txt"
        ) from exc


def _sanitize_col(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", str(name).strip().lower())
    s = re.sub(r"_+", "_", s).strip("_")
    if not s:
        s = "col"
    if s[0].isdigit():
        s = f"col_{s}"
    return s


def _normalise_columns(pl, frame: Any) -> Any:
    rename_map: dict[str, str] = {}
    seen: dict[str, int] = {}

    for col in frame.columns:
        base = _sanitize_col(col)
        idx = seen.get(base, 0)
        alias = base if idx == 0 else f"{base}_{idx + 1}"
        seen[base] = idx + 1
        rename_map[col] = alias

    frame = frame.rename(rename_map)

    str_cols = [c for c in frame.columns if frame[c].dtype == pl.Utf8]
    if str_cols:
        frame = frame.with_columns([pl.col(c).str.strip_chars() for c in str_cols])

    return frame


def _write_empty_parquet(
    pl,
    out_path: Path,
    columns: list[str],
) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    empty = pl.DataFrame({c: pl.Series(name=c, values=[], dtype=pl.Utf8) for c in columns})
    empty.write_parquet(str(out_path))


def _read_tabular(pl, source_path: Path, sheet: str) -> Any:
    suffix = source_path.suffix.lower()
    if suffix == ".csv":
        return pl.read_csv(source_path)
    if suffix in {".xlsx", ".xls"}:
        def _first_if_dict(result: Any) -> Any:
            if isinstance(result, dict):
                return next(iter(result.values()))
            return result
        try:
            return _first_if_dict(pl.read_excel(source_path, sheet_name=sheet))
        except Exception:
            # sheet_id=1 is the first sheet in Polars 1.x (0 returns all sheets as dict)
            return _first_if_dict(pl.read_excel(source_path, sheet_id=1))
    raise ValueError(f"Unsupported source format: {source_path}")


def _report_type_for_source(source_key: str, source_cfg: dict[str, Any]) -> str | None:
    options = source_cfg.get("options") or {}
    report_type = str(options.get("report_type", "")).strip().lower()
    if report_type in {"revenue", "backlog", "order_backlog", "gl", "gl_transactions",
                       "item_cost", "itemcost"}:
        if report_type == "order_backlog":
            return "backlog"
        if report_type == "gl_transactions":
            return "gl"
        if report_type == "itemcost":
            return "item_cost"
        return report_type

    key = source_key.lower()
    if "revenue" in key:
        return "revenue"
    if "backlog" in key or "order_backlog" in key:
        return "backlog"
    if key.startswith("gl") or "gl_" in key or "gl_transactions" in key:
        return "gl"
    if "itemcost" in key or "item_cost" in key:
        return "item_cost"
    return None


def _infer_source_domain(source_key: str, dest_filename: str) -> str:
    """Identify the business domain from source_key or dest_filename."""
    combined = (source_key + " " + dest_filename).upper()
    for domain_tag in ("HSIOCAN", "HSIOUSA", "HSIOCHN", "HSIOCFC", "HSIOVTNM", "HSIOIN"):
        if domain_tag in combined:
            return domain_tag
    return ""


def _enabled_raw_sources(config: dict[str, Any], raw_dir: Path) -> dict[str, list[_RawSourceInfo]]:
    grouped: dict[str, list[_RawSourceInfo]] = {"revenue": [], "backlog": [], "gl": [], "item_cost": []}
    sources = config.get("download_sources") or {}

    for source_key, source_cfg in sources.items():
        if not source_cfg.get("enabled"):
            continue

        dest_filename = source_cfg.get("dest_filename")
        if not dest_filename:
            continue

        report_type = _report_type_for_source(source_key, source_cfg)
        if report_type not in grouped:
            continue

        source_domain = _infer_source_domain(source_key, str(dest_filename))
        grouped[report_type].append(
            _RawSourceInfo(
                path=raw_dir / str(dest_filename),
                source_key=source_key,
                source_file=str(dest_filename),
                source_domain=source_domain,
            )
        )

    return grouped


def _prepare_many(
    pl,
    logical_name: str,
    sources: list[_RawSourceInfo],
    out_path: Path,
    sheet: str,
    result: PrepareResult,
    required: bool,
    stamp_source_metadata: bool = False,
) -> None:
    if not sources:
        result.files_skipped[logical_name] = "no enabled sources configured in settings.xlsx"
        return

    missing = [s for s in sources if not s.path.exists()]
    if missing:
        missing_list = ", ".join(str(s.path.name) for s in missing)
        if required:
            raise FileNotFoundError(
                f"Required source files missing for {logical_name}: {missing_list}\n"
                f"Expected under: {sources[0].path.parent}\n"
                "Ensure they are promoted from raw_temp before running the pipeline."
            )
        result.files_skipped[logical_name] = f"missing: {missing_list}"
        return

    frames: list[Any] = []
    for src in sources:
        logger.info("Preparing %-35s -> %s", str(src.path), str(out_path))
        frame = _read_tabular(pl, src.path, sheet)
        if stamp_source_metadata:
            # Normalise per-frame so metadata columns land with clean names
            frame = _normalise_columns(pl, frame)
            frame = frame.with_columns([
                pl.lit(src.source_key).alias("source_key"),
                pl.lit(src.source_file).alias("source_file"),
                pl.lit(src.source_domain).alias("source_domain"),
            ])
        frames.append(frame)

    merged = frames[0] if len(frames) == 1 else pl.concat(frames, how="diagonal_relaxed")

    if stamp_source_metadata:
        # Fill domain from source_domain where the original domain column is absent or blank
        if "domain" not in merged.columns:
            merged = merged.with_columns(pl.col("source_domain").alias("domain"))
        else:
            merged = merged.with_columns(
                pl.when(
                    pl.col("domain").is_null()
                    | (pl.col("domain").cast(pl.Utf8).str.strip_chars() == "")
                )
                .then(pl.col("source_domain"))
                .otherwise(pl.col("domain"))
                .alias("domain")
            )
    else:
        merged = _normalise_columns(pl, merged)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    merged.write_parquet(str(out_path))
    result.files_written[logical_name] = str(out_path)
    logger.info("  Written %d rows, %d columns", len(merged), len(merged.columns))


def _prepare_one(
    pl,
    logical_name: str,
    source_path: Path,
    out_path: Path,
    sheet: str,
    result: PrepareResult,
    required: bool,
) -> None:
    if not source_path.exists():
        if required:
            raise FileNotFoundError(
                f"Required file missing: {source_path}\n"
                "Ensure it has been promoted from raw_temp before running the pipeline."
            )
        result.files_skipped[logical_name] = f"not found: {source_path}"
        return

    frame = _read_tabular(pl, source_path, sheet)
    frame = _normalise_columns(pl, frame)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    frame.write_parquet(str(out_path))
    result.files_written[logical_name] = str(out_path)


def _prepare_sqldb_lookups(
    pl,
    snap_dir: Path,
    mappings_current: Path,
    prepared_dir: Path,
    result: PrepareResult,
) -> None:
    """Prepare SQL DB 2026 lookup tables to prepared parquet.

    Resolution order for each file (mirrors ItemGroupMapping behaviour):
      1. mappings/snapshots/YYYY/MM/<filename>  — month-specific snapshot
      2. mappings/current/<filename>             — standing current version

    item_cost_lookup is REQUIRED — a missing file raises FileNotFoundError
    because an empty lookup silently zeros out all allocation fields (DM$, DL,
    Burden, Landing, TOR Total) in mart_sqldb without any visible error.

    All other lookups that are not found fall back to empty placeholder parquet
    with a warning, since their absence only affects reporting labels.
    """
    # (logical_name, source_filename, output_filename, required, fallback_columns)
    lookups: list[tuple[str, str, str, bool, list[str]]] = [
        (
            "item_cost_lookup",
            "item_cost_lookup.xlsx",
            "item_cost_lookup.parquet",
            True,   # REQUIRED — empty lookup zeros all allocation columns
            ["warehouse_code", "item_number", "consol_usd_dm_unit",
             "consol_usd_dl_unit", "consol_usd_burden_unit",
             "tor_landing_unit", "tor_total_unit"],
        ),
        (
            "customer_oem_lookup",
            "customer_oem_lookup.xlsx",
            "customer_oem_lookup.parquet",
            False,
            ["end_cust_key", "oem_re"],
        ),
        (
            "billto_customer_lookup",
            "billto_customer_lookup.xlsx",
            "billto_customer_lookup.parquet",
            False,
            ["bill_to_key", "billto_cust_name_re"],
        ),
        (
            "country_lookup",
            "country_lookup.xlsx",
            "country_lookup.parquet",
            False,
            ["ship_to_country_key", "country_re"],
        ),
        (
            "wh_cost_multiplier",
            "wh_cost_multiplier.xlsx",
            "wh_cost_multiplier.parquet",
            False,
            ["emt_supplier2", "multiplier"],
        ),
        (
            "wh_reporting_lookup",
            "wh_reporting_lookup.xlsx",
            "wh_reporting_lookup.parquet",
            False,
            ["emt_supplier2", "wh_re"],
        ),
        (
            "bill_to_exclude",
            "BillToExclude.xlsx",
            "bill_to_exclude.parquet",
            False,
            ["domain", "bill_to_exclude"],
        ),
    ]

    for logical_name, src_filename, out_filename, required, fallback_cols in lookups:
        out_path = prepared_dir / out_filename

        snap_candidate = snap_dir / src_filename
        current_candidate = mappings_current / src_filename

        if snap_candidate.exists():
            src_path = snap_candidate
        elif current_candidate.exists():
            src_path = current_candidate
            result.warnings.append(
                f"Mapping snapshot not found for {src_filename}; "
                f"using current mapping fallback."
            )
        else:
            if required:
                raise FileNotFoundError(
                    f"Required mapping file not found: {src_filename}\n"
                    f"  Checked snapshot : {snap_candidate}\n"
                    f"  Checked current  : {current_candidate}\n"
                    f"Without this file all allocation columns (DM$, DL, Burden, "
                    f"Landing, TOR Total) in mart_sqldb will be zero.\n"
                    f"Provide the file in mappings/current/ or "
                    f"mappings/snapshots/YYYY/MM/ before running the pipeline."
                )
            _write_empty_parquet(pl, out_path, fallback_cols)
            result.files_written[logical_name] = str(out_path)
            result.warnings.append(
                f"{src_filename} not found in snapshot or mappings/current/; "
                f"wrote empty placeholder for {logical_name}"
            )
            continue

        _prepare_one(
            pl,
            logical_name=logical_name,
            source_path=src_path,
            out_path=out_path,
            sheet="Sheet1",
            result=result,
            required=required,
        )


_ITEM_COST_FX_DEFAULTS = [
    ("HSIOVTNM", 1.0,   "Item-cost currency is already USD"),
    ("HSIOCHN",  0.15,  "China/CFC item-cost conversion to USD"),
    ("HSIOCFC",  0.15,  "China/CFC item-cost conversion to USD"),
    ("HSIOIN",   0.010, "India item-cost conversion to USD"),
    ("DEFAULT",  1.0,   "Default fallback rate"),
]


def _prepare_fx_rates_lookup(pl, prepared_dir: Path, result: PrepareResult) -> None:
    """Write map_item_cost_fx_rates.parquet from CSV or built-in defaults."""
    out_path = prepared_dir / "map_item_cost_fx_rates.parquet"
    csv_path = Path("data/mappings/map_item_cost_fx_rates.csv")

    if csv_path.exists():
        df = pl.read_csv(csv_path)
        df = df.with_columns([
            pl.col("domain").str.strip_chars().str.to_uppercase(),
            pl.col("item_cost_fx_rate").cast(pl.Float64),
            pl.col("currency_note").str.strip_chars(),
        ])
    else:
        result.warnings.append(
            f"FX rates CSV not found: {csv_path}; using built-in defaults for map_item_cost_fx_rates.parquet"
        )
        df = pl.DataFrame({
            "domain":           [r[0] for r in _ITEM_COST_FX_DEFAULTS],
            "item_cost_fx_rate":[r[1] for r in _ITEM_COST_FX_DEFAULTS],
            "currency_note":    [r[2] for r in _ITEM_COST_FX_DEFAULTS],
        })

    out_path.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(str(out_path))
    result.files_written["map_item_cost_fx_rates"] = str(out_path)


def prepare(month: str, config: dict[str, Any]) -> PrepareResult:
    pl = _import_polars()

    year, month_num = month.split("-")
    paths = config["paths"]
    transform_cfg = config.get("transform", {})
    sheet = str(transform_cfg.get("excel_data_sheet", "Sheet1"))

    prepared_dir = Path("data") / "prepared" / year / month_num
    prepared_dir.mkdir(parents=True, exist_ok=True)

    result = PrepareResult(prepared_dir=str(prepared_dir))

    raw_dir = Path(paths["raw_month_dir"])
    raw_sources = _enabled_raw_sources(config, raw_dir)

    _prepare_many(
        pl,
        logical_name="revenue",
        sources=raw_sources["revenue"],
        out_path=prepared_dir / "revenue.parquet",
        sheet=sheet,
        result=result,
        required=bool(raw_sources["revenue"]),
        stamp_source_metadata=True,
    )
    _prepare_many(
        pl,
        logical_name="backlog",
        sources=raw_sources["backlog"],
        out_path=prepared_dir / "backlog.parquet",
        sheet=sheet,
        result=result,
        required=bool(raw_sources["backlog"]),
    )
    _prepare_many(
        pl,
        logical_name="gl_transactions",
        sources=raw_sources["gl"],
        out_path=prepared_dir / "gl_transactions.parquet",
        sheet=sheet,
        result=result,
        required=bool(raw_sources["gl"]),
    )
    _prepare_many(
        pl,
        logical_name="item_cost",
        sources=raw_sources["item_cost"],
        out_path=prepared_dir / "item_cost.parquet",
        sheet=sheet,
        result=result,
        required=False,
        stamp_source_metadata=True,
    )

    # Keep SQLMesh staging robust when optional files are absent.
    if "backlog" not in result.files_written:
        backlog_path = prepared_dir / "backlog.parquet"
        _write_empty_parquet(
            pl,
            backlog_path,
            [
                "snapshot_date",
                "customer_code",
                "item_code",
                "site_code",
                "order_number",
                "order_value",
                "quantity",
                "expected_ship_date",
            ],
        )
        result.files_written["backlog"] = str(backlog_path)
        result.warnings.append("backlog source missing; wrote empty backlog.parquet placeholder")
        result.files_skipped.pop("backlog", None)

    if "gl_transactions" not in result.files_written:
        gl_path = prepared_dir / "gl_transactions.parquet"
        _write_empty_parquet(
            pl,
            gl_path,
            [
                "date",
                "account_code",
                "description",
                "debit",
                "credit",
                "reference",
                "period",
                "journal_type",
            ],
        )
        result.files_written["gl_transactions"] = str(gl_path)
        result.warnings.append("gl source missing; wrote empty gl_transactions.parquet placeholder")
        result.files_skipped.pop("gl_transactions", None)

    if "item_cost" not in result.files_written:
        item_cost_path = prepared_dir / "item_cost.parquet"
        _write_empty_parquet(
            pl,
            item_cost_path,
            [
                "cost_set", "cost_set_type", "item", "description_1", "site",
                "cost_total", "cost_update",
                "material_tl", "labor_tl", "burden_tl", "overhead_tl", "subcontract_tl",
                "material_ll", "labor_ll", "burden_ll", "overhead_ll", "subcontract_ll",
                "source_key", "source_file", "source_domain",
            ],
        )
        result.files_written["item_cost"] = str(item_cost_path)
        # Prominent warning: empty item_cost.parquet means stg_item_cost has zero rows,
        # so the domain+site+item join in mart_sqldb will never match and the
        # ic_dm_usd_unit / ic_dl_usd_unit / ic_burden_usd_unit / ic_landing_usd_unit
        # fields will all be NULL → allocation via stg_item_cost (not map_item_cost)
        # will produce zero. Enable item_cost download sources in settings.xlsx to fix.
        result.warnings.append(
            "ALLOCATION WARNING: No item_cost sources are enabled or available. "
            "item_cost.parquet written as empty placeholder. "
            "stg_item_cost will have zero rows, so domain+site+item cost lookups "
            "in mart_sqldb will all be NULL. "
            "Enable item_cost download sources in settings.xlsx for the QAD ITEMCOST reports."
        )
        result.files_skipped.pop("item_cost", None)

    snap_dir = Path(paths["snapshot_dir"])

    def _mapping_path(path_key: str) -> Path | None:
        current = Path(paths[path_key]) if paths.get(path_key) else None
        if current is None:
            return None

        snap_candidate = snap_dir / current.name
        if snap_candidate.exists():
            return snap_candidate

        if current.exists():
            result.warnings.append(
                f"Mapping snapshot not found for {current.name}; using current mapping fallback."
            )
            return current

        return None

    for mapping_key, out_name in [
        ("customer_mapping", "customer_mapping.parquet"),
        ("account_mapping", "account_mapping.parquet"),
        ("item_mapping", "item_mapping.parquet"),
        ("site_mapping", "site_mapping.parquet"),
    ]:
        src = _mapping_path(mapping_key)
        if src is None:
            result.files_skipped[mapping_key] = f"not configured or missing in settings/snapshot: {mapping_key}"
            continue
        _prepare_one(pl, mapping_key, src, prepared_dir / out_name, sheet, result, required=False)

    if "site_mapping" not in result.files_written:
        site_path = prepared_dir / "site_mapping.parquet"
        _write_empty_parquet(
            pl,
            site_path,
            ["site_code", "site_name", "region", "country", "reporting_currency", "currency"],
        )
        result.files_written["site_mapping"] = str(site_path)
        result.warnings.append("site mapping missing; wrote empty site_mapping.parquet placeholder")
        result.files_skipped.pop("site_mapping", None)

    mappings_current = Path(paths.get("mappings_current", "mappings/current"))
    item_group_name = "ItemGroupMapping.xlsx"
    item_group_src = (snap_dir / item_group_name) if (snap_dir / item_group_name).exists() else (mappings_current / item_group_name)
    _prepare_one(
        pl,
        logical_name="item_group_mapping",
        source_path=item_group_src,
        out_path=prepared_dir / "item_group_mapping.parquet",
        sheet=sheet,
        result=result,
        required=False,
    )

    item_group_out = prepared_dir / "item_group_mapping.parquet"
    if item_group_out.exists():
        item_group_frame = pl.read_parquet(str(item_group_out))
        if "item_group" not in item_group_frame.columns and "itemgroup" in item_group_frame.columns:
            item_group_frame = item_group_frame.rename({"itemgroup": "item_group"})
            item_group_frame.write_parquet(str(item_group_out))

    for source_key, source_cfg in (config.get("download_sources") or {}).items():
        if not source_cfg.get("enabled"):
            continue
        dest_filename = source_cfg.get("dest_filename")
        if not dest_filename:
            continue
        stem = Path(str(dest_filename)).stem.lower()
        _prepare_one(
            pl,
            logical_name=stem,
            source_path=raw_dir / str(dest_filename),
            out_path=prepared_dir / f"{stem}.parquet",
            sheet=sheet,
            result=result,
            required=False,
        )

    _prepare_sqldb_lookups(pl, snap_dir, mappings_current, prepared_dir, result)
    _prepare_fx_rates_lookup(pl, prepared_dir, result)

    logger.info(
        "Preparation complete: %d files written, %d skipped, %d warnings",
        len(result.files_written),
        len(result.files_skipped),
        len(result.warnings),
    )

    return result


def main() -> None:
    import argparse
    from colorama import Fore, Style, init as colorama_init

    colorama_init(autoreset=True)

    parser = argparse.ArgumentParser(description="Prepare raw Excel/CSV files to Parquet for SQLMesh")
    parser.add_argument("--month", required=False, help="YYYY-MM (default: settings.xlsx month)")
    parser.add_argument("--config", default="config/settings.xlsx", help="settings.xlsx path")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)-8s  %(message)s", datefmt="%H:%M:%S")

    config = load_settings(args.config)
    month = args.month or str(config.get("month", ""))
    if not month:
        print(Fore.RED + "ERROR: report month not set.")
        sys.exit(1)

    print(Fore.CYAN + f"Preparing data for {month}...")
    result = prepare(month, config)

    print(Fore.GREEN + Style.BRIGHT + f"\nPrepared {len(result.files_written)} file(s) in {result.prepared_dir}")
    for k, v in result.files_written.items():
        print(f"  {k:<24} {v}")
    if result.files_skipped:
        print(Fore.YELLOW + f"\nSkipped {len(result.files_skipped)} file(s):")
        for k, v in result.files_skipped.items():
            print(Fore.YELLOW + f"  {k:<24} {v}")
    if result.warnings:
        print(Fore.YELLOW + f"\nWarnings: {len(result.warnings)}")
        for w in result.warnings:
            print(Fore.YELLOW + f"  - {w}")


if __name__ == "__main__":
    main()
