from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

if __package__ in {None, ""}:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from src.utils import list_finalized_months, sha256_file
else:
    from .utils import list_finalized_months, sha256_file


def _git_commit() -> str:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return "not a git repo"


def _find_prior_manifest(month_output_dir: Path, current_version: int) -> "Path | None":
    """Return report_meta.json from the highest version < current_version, or None."""
    if not month_output_dir.exists():
        return None
    best_version = 0
    best_path: "Path | None" = None
    for vdir in month_output_dir.iterdir():
        if not vdir.is_dir() or not vdir.name.startswith("v"):
            continue
        try:
            n = int(vdir.name[1:])
        except ValueError:
            continue
        if n < current_version and n > best_version:
            p = vdir / "report_meta.json"
            if p.is_file():
                best_version = n
                best_path = p
    return best_path


def _months_between(start: str, end_exclusive: str) -> list[str]:
    """Return list of YYYY-MM strings from start up to (but not including) end_exclusive."""
    sy, sm = int(start[:4]), int(start[5:7])
    ey, em = int(end_exclusive[:4]), int(end_exclusive[5:7])
    result = []
    y, m = sy, sm
    while (y, m) < (ey, em):
        result.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m, y = 1, y + 1
    return result


def _print_revenue_warning(delta_pct: float) -> None:
    try:
        from colorama import Fore, Style  # type: ignore

        bar = "=" * 62
        print(Fore.YELLOW + bar)
        print(Fore.YELLOW + f"  WARNING: Revenue changed by {delta_pct:.1f}% vs prior run.")
        print(Fore.YELLOW + "  Review carefully before distributing this report.")
        print(Fore.YELLOW + bar + Style.RESET_ALL)
    except ImportError:
        bar = "=" * 62
        print(bar)
        print(f"  WARNING: Revenue changed by {delta_pct:.1f}% vs prior run.")
        print("  Review carefully before distributing this report.")
        print(bar)


def write_manifest(
    month: str,
    config: dict,
    snapshot_meta: dict,
    validation_report,
    transform_result,
    export_result,
    report_path: str,
    duration_seconds: float,
) -> str:
    paths = config["paths"]
    year, month_num = month.split("-")
    run_version = int(config["run_version"])
    output_version_dir = Path(paths["output_version_dir"])
    raw_month_dir = Path(paths["raw_month_dir"])
    manifest_path = output_version_dir / "report_meta.json"

    # --- Inputs: raw files ---
    raw_files: dict[str, dict] = {}
    raw_key_map = [
        ("revenue", "revenue_filename", "raw_revenue_path"),
        ("backlog", "backlog_filename", "raw_backlog_path"),
        ("gl", "gl_filename", "raw_gl_path"),
    ]
    for _key, filename_key, path_key in raw_key_map:
        filename = paths.get(filename_key, "")
        raw_path = Path(paths.get(path_key, str(raw_month_dir / filename)))
        if raw_path.is_file():
            raw_files[filename] = {
                "path": str(raw_path),
                "sha256": sha256_file(str(raw_path)),
                "size_bytes": raw_path.stat().st_size,
            }

    # --- Inputs: promote log ---
    promote_log: object = {}
    promote_log_path = raw_month_dir / "promote_log.json"
    if promote_log_path.is_file():
        try:
            with promote_log_path.open("r", encoding="utf-8") as fh:
                promote_log = json.load(fh)
        except (json.JSONDecodeError, OSError):
            pass

    # --- Validation section ---
    val_passed = getattr(validation_report, "passed", False)
    val_errors = len(getattr(validation_report, "errors", []))
    val_warnings = len(getattr(validation_report, "warnings", []))
    val_checks = getattr(validation_report, "checks_run", 0)

    # --- Transform section ---
    tr_row_counts: dict = getattr(transform_result, "row_counts", {})
    tr_warnings: list = getattr(transform_result, "warnings", [])

    # --- Export section ---
    if hasattr(export_result, "curated_dir"):
        curated_dir = str(export_result.curated_dir)
        readable_dir = str(export_result.readable_dir)
        export_output_files = getattr(export_result, "output_files", {})
    else:
        curated_dir = paths.get("curated_version_dir", "")
        readable_dir = paths.get("readable_version_dir", "")
        export_output_files = {}

    # Serialise export files — values may be dicts or dataclass-like objects
    export_files_serialised: dict[str, dict] = {}
    for k, v in export_output_files.items():
        if isinstance(v, dict):
            export_files_serialised[k] = v
        elif hasattr(v, "__dict__"):
            export_files_serialised[k] = v.__dict__
        else:
            export_files_serialised[k] = str(v)

    # --- Report sha256 ---
    report_sha = sha256_file(report_path) if Path(report_path).is_file() else ""

    # --- Control totals ---
    ct: dict = getattr(transform_result, "control_totals", {})
    control_totals = {
        "month_revenue": ct.get("month_revenue", 0.0),
        "month_revenue_reporting": ct.get("month_revenue_reporting", 0.0),
        "month_backlog_value": ct.get("month_backlog_value", 0.0),
        "month_gl_debits": ct.get("month_gl_debits", 0.0),
        "month_gl_credits": ct.get("month_gl_credits", 0.0),
        "ytd_revenue": ct.get("ytd_revenue", 0.0),
        "ytd_revenue_reporting": ct.get("ytd_revenue_reporting", 0.0),
    }

    # --- Prior run comparison ---
    prior_manifest_file = _find_prior_manifest(output_version_dir.parent, run_version)
    prior_version: "int | None" = None
    revenue_delta_pct: "float | None" = None
    comparison_status = "first_run"

    if prior_manifest_file is not None:
        try:
            with prior_manifest_file.open("r", encoding="utf-8") as fh:
                prior_data = json.load(fh)
            prior_version = prior_data.get("run_version")
            prior_rev = float(prior_data.get("control_totals", {}).get("month_revenue", 0) or 0)
            curr_rev = control_totals["month_revenue"]
            if prior_rev != 0:
                revenue_delta_pct = abs(curr_rev - prior_rev) / abs(prior_rev) * 100
                threshold = float(
                    config.get("thresholds", {}).get("revenue_delta_warning_pct", 0.5)
                )
                if revenue_delta_pct > threshold:
                    comparison_status = "warning"
                    _print_revenue_warning(revenue_delta_pct)
                else:
                    comparison_status = "ok"
            else:
                comparison_status = "ok"
        except (json.JSONDecodeError, OSError, TypeError, ValueError):
            pass

    prior_run_comparison = {
        "prior_version": prior_version,
        "revenue_delta_pct": revenue_delta_pct,
        "status": comparison_status,
    }

    # --- YTD summary ---
    ytd_start_month = paths.get("ytd_start_month", f"{year}-01")
    finalized_available = list_finalized_months(config)
    finalized_included = [m for m in finalized_available if m < month]
    months_in_ytd = _months_between(ytd_start_month, month)
    missing_finalized = [m for m in months_in_ytd if m not in finalized_available]

    ytd_summary = {
        "ytd_start_month": ytd_start_month,
        "current_month": month,
        "finalized_months_available": finalized_available,
        "finalized_months_included": finalized_included,
        "missing_finalized_months": missing_finalized,
    }

    # --- Assemble and write ---
    manifest = {
        "pipeline_name": config.get("title", "Monthly Financial Report"),
        "company": config.get("company", ""),
        "month": month,
        "run_version": run_version,
        "run_timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "duration_seconds": round(duration_seconds, 2),
        "git_commit": _git_commit(),
        "settings_file": "config/settings.xlsx",
        "inputs": {
            "raw_files": raw_files,
            "mapping_snapshots": snapshot_meta.get("files", {}),
            "promote_log": promote_log,
        },
        "validation": {
            "passed": val_passed,
            "errors": val_errors,
            "warnings": val_warnings,
            "checks_run": val_checks,
        },
        "transform": {
            "tables": tr_row_counts,
            "warnings": tr_warnings,
        },
        "outputs": {
            "curated_dir": curated_dir,
            "readable_dir": readable_dir,
            "files": export_files_serialised,
            "report": {
                "path": str(report_path),
                "sha256": report_sha,
            },
        },
        "control_totals": control_totals,
        "prior_run_comparison": prior_run_comparison,
        "ytd_summary": ytd_summary,
    }

    output_version_dir.mkdir(parents=True, exist_ok=True)
    with manifest_path.open("w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)
        fh.write("\n")

    return str(manifest_path)
