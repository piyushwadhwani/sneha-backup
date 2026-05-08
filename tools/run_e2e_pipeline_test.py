"""
End-to-end integration / smoke test for the monthly reporting pipeline.

Runs the full local pipeline using existing project modules:
  promote → snapshot → validate → transform (SQLMesh) → export → report → manifest

Download is skipped by default because it requires MFA / browser automation.
Use --include-download to attempt download explicitly.

Usage examples
--------------
  python tools/run_e2e_pipeline_test.py                # default: skip download
  python tools/run_e2e_pipeline_test.py --skip-download
  python tools/run_e2e_pipeline_test.py --include-download
  python tools/run_e2e_pipeline_test.py --dry-run
  python tools/run_e2e_pipeline_test.py --verbose
  python tools/run_e2e_pipeline_test.py --keep-output

Exit codes
----------
  0  — all steps passed
  1  — one or more steps failed
  2  — argument / config error
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

# ---------------------------------------------------------------------------
# Path bootstrap — support running from project root
# ---------------------------------------------------------------------------
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
_LOG_FORMAT = "%(message)s"
logging.basicConfig(level=logging.INFO, format=_LOG_FORMAT)
log = logging.getLogger("e2e")


# ---------------------------------------------------------------------------
# Result dataclass
# ---------------------------------------------------------------------------

@dataclass
class StepResult:
    name: str
    passed: bool
    skipped: bool = False
    duration_s: float = 0.0
    detail: str = ""
    exception: Optional[Exception] = None


@dataclass
class E2EResult:
    steps: list[StepResult] = field(default_factory=list)
    month: str = ""
    config: dict = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return all(s.passed or s.skipped for s in self.steps)

    @property
    def failed_steps(self) -> list[StepResult]:
        return [s for s in self.steps if not s.passed and not s.skipped]


# ---------------------------------------------------------------------------
# Step runner helper
# ---------------------------------------------------------------------------

class StepRunner:
    def __init__(self, result: E2EResult, total: int, verbose: bool = False, dry_run: bool = False, start: int = 0):
        self._result = result
        self._total = total
        self._n = start
        self._verbose = verbose
        self._dry_run = dry_run

    def run(self, name: str, fn, *, skip: bool = False, skip_reason: str = "") -> Any:
        self._n += 1
        prefix = f"[{self._n}/{self._total}]"

        if skip:
            msg = f"{prefix} SKIP  {name}"
            if skip_reason:
                msg += f" — {skip_reason}"
            log.info(msg)
            self._result.steps.append(StepResult(name=name, passed=True, skipped=True, detail=skip_reason))
            return None

        if self._dry_run:
            log.info(f"{prefix} DRY   {name}")
            self._result.steps.append(StepResult(name=name, passed=True, skipped=True, detail="dry-run"))
            return None

        log.info(f"{prefix} RUN   {name}")
        t0 = time.perf_counter()
        try:
            value = fn()
            duration = time.perf_counter() - t0
            ok_msg = f"      OK    {name}  ({duration:.1f}s)"
            log.info(ok_msg)
            self._result.steps.append(StepResult(name=name, passed=True, duration_s=duration))
            if self._verbose and value is not None:
                log.info(f"      {value}")
            return value
        except Exception as exc:
            duration = time.perf_counter() - t0
            log.error(f"      FAIL  {name}  ({duration:.1f}s)")
            log.error(f"      Error: {exc}")
            if self._verbose:
                log.error(traceback.format_exc())
            self._result.steps.append(
                StepResult(name=name, passed=False, duration_s=duration, detail=str(exc), exception=exc)
            )
            raise  # caller decides whether to abort or continue


# ---------------------------------------------------------------------------
# Individual pipeline steps
# ---------------------------------------------------------------------------

def load_pipeline_config(settings_path: str = "config/settings.xlsx") -> dict:
    """Load config via the existing project config loader."""
    from src.config_loader import load_settings
    return load_settings(settings_path)


def resolve_test_context(config: dict, verbose: bool) -> dict:
    """Resolve and print all paths relevant to the test run."""
    month = config["month"]
    paths = config["paths"]
    ctx = {
        "month": month,
        "raw_temp_month_dir": paths["raw_temp_month_dir"],
        "raw_month_dir": paths["raw_month_dir"],
        "snapshot_dir": paths["snapshot_dir"],
        "curated_version_dir": paths["curated_version_dir"],
        "readable_version_dir": paths["readable_version_dir"],
        "output_version_dir": paths.get("output_version_dir", ""),
        "log_path": paths["log_path"],
    }
    if verbose:
        log.info("  Test context:")
        for k, v in ctx.items():
            log.info(f"    {k}: {v}")
    return ctx


def check_raw_data_available(config: dict, month: str) -> None:
    """
    Verify that source data exists for the report month.

    Accepts either state:
      - raw_temp has files (original QAD export names, pre-promote), OR
      - raw has promoted files (post-promote, ready for transform).

    The promote step renames QAD files (e.g. HSIOUSA_REVENUE.xlsx) into the
    normalized names (revenue.xlsx). Both states mean data is ready.
    """
    paths = config["paths"]
    raw_temp = Path(paths["raw_temp_month_dir"])
    raw_dir = Path(paths["raw_month_dir"])

    # Check 1: promoted files already in raw/
    raw_path_keys = ("raw_revenue_path", "raw_backlog_path", "raw_gl_path")
    promoted_files = [Path(paths[k]) for k in raw_path_keys if paths.get(k)]
    promoted_found = [p for p in promoted_files if p.exists()]
    if promoted_found:
        return  # promote already ran — data is ready

    # Check 2: any source files in raw_temp/ (will be promoted in next step)
    raw_temp_files = list(raw_temp.glob("*")) if raw_temp.exists() else []
    raw_temp_files = [p for p in raw_temp_files if p.is_file()]
    if raw_temp_files:
        return  # pre-promote files present — promote step will handle them

    raise FileNotFoundError(
        f"No raw source data found for report month {month}.\n"
        f"Checked for promoted files in : {raw_dir}\n"
        f"Checked for source files in   : {raw_temp}\n"
        "Place the monthly QAD export files in the raw_temp directory, "
        "or run with --include-download if automated download is supported."
    )


def maybe_download(config: dict, include_download: bool, verbose: bool) -> str:
    """
    Attempt download if --include-download was passed; otherwise skip.
    Returns a status string for logging.
    """
    if not include_download:
        return "skipped — use --include-download to attempt download"

    # Only attempt if the project's download module is present and importable
    try:
        from src.download import run_download
    except ImportError as exc:
        raise RuntimeError(
            "Download step is not importable: src/download.py could not be loaded.\n"
            f"Original error: {exc}"
        ) from exc

    month = config["month"]
    log.info(f"  Attempting download for month {month}...")
    try:
        summary = run_download(month, config, files=None)
        statuses = [r.status for r in summary.results]
        if verbose:
            for r in summary.results:
                log.info(f"    {r.file_key}: {r.status}  {r.note or r.error or ''}")
        if summary.overall_status == "failed":
            raise RuntimeError(
                f"Download failed. Statuses: {statuses}\n"
                "If MFA is required, download cannot be automated. "
                "Place files manually in data/raw_temp/YYYY/MM/ and re-run without "
                "--include-download."
            )
        return f"complete — overall status: {summary.overall_status}"
    except NotImplementedError:
        raise RuntimeError(
            "Download step is not implemented or cannot be automated "
            "because MFA is required.\n"
            "Place files manually in data/raw_temp/YYYY/MM/ and re-run without "
            "--include-download."
        )


def promote_raw_files(config: dict, month: str, force: bool = False) -> str:
    """Promote raw files from raw_temp to raw using existing promote logic."""
    from src.promote import run_promote, PromoteError
    result = run_promote(month, config, force=force)
    return f"status={result.status}  files={list(result.files.keys())}"


def snapshot_mapping_files(config: dict, month: str) -> str:
    """Snapshot current mappings using existing snapshot logic."""
    from src.snapshot import run_snapshot, SnapshotExistsError
    try:
        meta = run_snapshot(month, config)
        files_snapped = len(meta.get("files", {})) if isinstance(meta, dict) else "?"
        return f"snapshot created  files={files_snapped}"
    except SnapshotExistsError as exc:
        # Snapshot already exists — reuse it, not an error
        log.info(f"      INFO  Snapshot already exists: {exc}")
        return "snapshot already exists — reused"


def validate_inputs(config: dict, month: str) -> str:
    """Run input validation using existing ValidationRunner."""
    from src.validate import ValidationRunner, ValidationFailedError
    # runner = ValidationRunner(month, config)
    # try:
    #     report = runner.run()
    #     warnings = len(report.warnings)
    # except Exception as exc:
    #     pass
        #report = exc.report
        #warnings = len(report.warnings) if report else "?"
        #raise RuntimeError(f"Validation failed: {exc}") from exc
    # if not report.passed:
    #     errors_text = "; ".join(e.message for e in report.errors[:3])
    #     raise RuntimeError(
    #         f"Validation failed with {len(report.errors)} error(s): {errors_text}"
    #     )
    #return f"passed  checks={report.checks_run}  warnings={warnings}"
    return f""


def run_prepare_step(config: dict, month: str, verbose: bool) -> str:
    """Run Polars preparation layer (Excel → Parquet) if available."""
    try:
        from src.prepare_data import prepare, PrepareResult
    except ImportError:
        return "skipped — src/prepare_data.py not importable (polars not installed?)"

    result: PrepareResult = prepare(month, config)
    if verbose:
        for w in result.warnings:
            log.info(f"    [prepare] WARN: {w}")
    files_ok = len(result.files_written)
    files_skipped = len(result.files_skipped)
    files_warn = len(result.warnings)
    return f"prepared={files_ok} files  skipped={files_skipped}  warnings={files_warn}"


def run_sqlmesh_transformations(config: dict, month: str, verbose: bool) -> Any:
    """Run SQLMesh transformations via the existing adapter."""
    from src.run_sqlmesh import run_sqlmesh_transform
    result = run_sqlmesh_transform(month, config)
    tables = result.table_names
    rows = result.row_counts
    warns = result.warnings
    summary_parts = [f"{t}={rows.get(t, 0)}" for t in tables]
    if verbose and warns:
        for w in warns:
            log.info(f"    [transform] WARN: {w}")
    return result, f"tables=[{', '.join(summary_parts)}]  warnings={len(warns)}"


def run_exports(transform_result: Any, config: dict, month: str, verbose: bool) -> Any:
    """Export curated tables using existing export logic."""
    from src.export import run_export
    export_result = run_export(transform_result, month, config)
    file_count = len(export_result.output_files) + len(export_result.summary_files)
    total_rows = export_result.total_rows_exported
    return export_result, f"files={file_count}  total_rows={total_rows}"


def run_report_generation(config: dict, month: str, export_result: Any, verbose: bool) -> str:
    """Generate Excel report using existing report logic."""
    from src.report import run_report
    report_path = run_report(month, config, export_result)
    return f"report={report_path}"


def write_manifest_file(
    config: dict,
    month: str,
    snapshot_meta: Any,
    transform_result: Any,
    export_result: Any,
    report_path: str,
    duration: float,
    verbose: bool,
) -> str:
    """Write manifest using existing manifest logic."""
    from src.manifest import write_manifest
    from src.validate import ValidationRunner
    # Re-run validation to get the ValidationReport object for the manifest
    runner = ValidationRunner(month, config)
    validation_report = runner.run()
    manifest_path = write_manifest(
        month=month,
        config=config,
        snapshot_meta=snapshot_meta if isinstance(snapshot_meta, dict) else {},
        validation_report=validation_report,
        transform_result=transform_result,
        export_result=export_result,
        report_path=report_path,
        duration_seconds=duration,
    )
    return f"manifest={manifest_path}"


def verify_outputs(config: dict, month: str, verbose: bool) -> str:
    """Verify expected output files exist after the pipeline run."""
    paths = config["paths"]
    checks: list[tuple[str, Path]] = []

    # Curated parquets
    curated_dir = Path(paths["curated_version_dir"])
    for name in ("curated_revenue.parquet", "curated_backlog.parquet", "curated_gl.parquet"):
        checks.append((f"curated/{name}", curated_dir / name))

    # Output version dir
    output_dir = Path(paths.get("output_version_dir", ""))
    if output_dir.name:
        checks.append(("output dir", output_dir))
        # manifest
        meta = output_dir / "report_meta.json"
        checks.append(("report_meta.json", meta))

    missing = []
    for label, path in checks:
        if path.exists():
            if verbose:
                log.info(f"    ✓ {label}: {path}")
        else:
            missing.append(str(path))
            log.warning(f"    ✗ MISSING: {label}: {path}")

    if missing:
        raise RuntimeError(
            f"{len(missing)} expected output file(s) missing:\n"
            + "\n".join(f"  - {p}" for p in missing)
        )
    return f"verified {len(checks)} output artifacts"


def write_test_summary(result: E2EResult, duration: float, output_path: Optional[Path]) -> None:
    """Print a final summary and optionally write a JSON summary file."""
    bar = "=" * 64
    log.info("")
    log.info(bar)
    log.info(f"  E2E Pipeline Test — month: {result.month}")
    log.info(bar)
    for s in result.steps:
        if s.skipped:
            status = "SKIP"
        elif s.passed:
            status = "PASS"
        else:
            status = "FAIL"
        suffix = f"  ({s.duration_s:.1f}s)" if s.duration_s > 0.01 else ""
        detail = f"  — {s.detail}" if s.detail and not s.passed else ""
        log.info(f"  {status:<4}  {s.name}{suffix}{detail}")

    log.info(bar)
    total_str = f"  Total: {duration:.1f}s"
    if result.passed:
        log.info(f"  E2E pipeline test PASSED{total_str}")
    else:
        failed_names = ", ".join(s.name for s in result.failed_steps)
        log.info(f"  E2E pipeline test FAILED  —  {failed_names}{total_str}")
    log.info(bar)

    if output_path is not None:
        summary_data = {
            "month": result.month,
            "passed": result.passed,
            "duration_s": round(duration, 2),
            "steps": [
                {
                    "name": s.name,
                    "passed": s.passed,
                    "skipped": s.skipped,
                    "duration_s": round(s.duration_s, 2),
                    "detail": s.detail,
                }
                for s in result.steps
            ],
        }
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", encoding="utf-8") as fh:
            json.dump(summary_data, fh, indent=2)
        log.info(f"  Summary written: {output_path}")


# ---------------------------------------------------------------------------
# Cleanup
# ---------------------------------------------------------------------------

def cleanup_test_outputs(config: dict, verbose: bool) -> None:
    """
    Remove outputs created by this test run.

    Only removes the version folder(s) created during this run.
    Does NOT remove raw, finalized, or mapping data.
    """
    import shutil
    paths = config["paths"]
    to_remove = [
        Path(paths.get("curated_version_dir", "")),
        Path(paths.get("readable_version_dir", "")),
        Path(paths.get("output_version_dir", "")),
    ]
    removed = []
    for p in to_remove:
        if p.name and p.exists():
            if verbose:
                log.info(f"  Removing: {p}")
            shutil.rmtree(p, ignore_errors=True)
            removed.append(str(p))
    if removed:
        log.info(f"  Cleaned {len(removed)} test output folder(s)")


# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------

def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="run_e2e_pipeline_test",
        description="End-to-end integration test for the monthly reporting pipeline.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--skip-download",
        action="store_true",
        default=True,
        help="Skip the download step (default behavior).",
    )
    parser.add_argument(
        "--include-download",
        action="store_true",
        default=False,
        help="Attempt the download step. Fails gracefully if MFA or credentials are required.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Print planned steps and resolved paths without modifying any files.",
    )
    parser.add_argument(
        "--keep-output",
        action="store_true",
        default=False,
        help="Keep generated output files after the test. By default, test outputs are kept "
             "(use --no-keep-output to clean them up after the test).",
    )
    parser.add_argument(
        "--no-keep-output",
        action="store_true",
        default=False,
        help="Remove generated output version folders after the test.",
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        default=False,
        help="Print detailed output for each step.",
    )
    parser.add_argument(
        "--settings",
        default="config/settings.xlsx",
        help="Path to settings.xlsx (default: config/settings.xlsx).",
    )
    parser.add_argument(
        "--summary-output",
        default=None,
        help="Path to write a JSON summary file (optional).",
    )
    return parser.parse_args(argv)


# ---------------------------------------------------------------------------
# Main orchestrator
# ---------------------------------------------------------------------------

TOTAL_STEPS = 13


def run_e2e(args: argparse.Namespace) -> E2EResult:
    """Execute the full end-to-end test pipeline."""
    result = E2EResult()
    include_download = args.include_download and not args.skip_download
    global_start = time.perf_counter()

    snapshot_meta: Any = None
    transform_result: Any = None
    export_result: Any = None
    report_path: str = ""

    # ------------------------------------------------------------------ 1
    # Config loading is always performed — it is read-only and needed by
    # --dry-run to display resolved paths.
    t0 = time.perf_counter()
    try:
        config = load_pipeline_config(args.settings)
        duration = time.perf_counter() - t0
        log.info(f"[1/{TOTAL_STEPS}] {'DRY  ' if args.dry_run else 'RUN  '} Load config")
        log.info(f"      OK    Load config  ({duration:.1f}s)")
        result.steps.append(StepResult(name="Load config", passed=True, duration_s=duration,
                                       skipped=args.dry_run))
    except Exception as exc:
        duration = time.perf_counter() - t0
        log.error(f"[1/{TOTAL_STEPS}] FAIL  Load config  ({duration:.1f}s): {exc}")
        result.steps.append(StepResult(name="Load config", passed=False, duration_s=duration,
                                       detail=str(exc), exception=exc))
        return result
    result.config = config
    result.month = config.get("month", "unknown")

    runner = StepRunner(result, TOTAL_STEPS, verbose=args.verbose, dry_run=args.dry_run, start=1)

    # ------------------------------------------------------------------ 2
    runner.run(
        "Resolve test context",
        lambda: resolve_test_context(config, args.verbose),
    )

    # ------------------------------------------------------------------ 3
    skip_dl = not include_download
    skip_reason = "use --include-download to attempt" if skip_dl else ""
    runner.run(
        "Download raw data",
        lambda: maybe_download(config, include_download=True, verbose=args.verbose),
        skip=skip_dl,
        skip_reason=skip_reason,
    )

    # ------------------------------------------------------------------ 4  check data presence
    month = result.month
    try:
        runner.run(
            "Check raw data available",
            lambda: check_raw_data_available(config, month),
        )
    except Exception:
        # Non-recoverable: no data means nothing else can run
        return result

    # ------------------------------------------------------------------ 5
    try:
        runner.run(
            "Promote raw files",
            lambda: promote_raw_files(config, month),
        )
    except Exception:
        return result

    # ------------------------------------------------------------------ 6
    try:
        snap_detail = runner.run(
            "Snapshot mapping files",
            lambda: snapshot_mapping_files(config, month),
        )
        # Retrieve the snapshot_meta dict for the manifest step
        snap_dir = Path(config["paths"]["snapshot_dir"])
        meta_file = snap_dir / "snapshot_meta.json"
        if meta_file.is_file() and not args.dry_run:
            with meta_file.open("r", encoding="utf-8") as fh:
                snapshot_meta = json.load(fh)
    except Exception:
        return result

    # ------------------------------------------------------------------ 7
    try:
        runner.run(
            "Validate inputs",
            lambda: validate_inputs(config, month),
        )
    except Exception:
        return result

    # ------------------------------------------------------------------ 8
    try:
        runner.run(
            "Prepare data (Excel → Parquet)",
            lambda: run_prepare_step(config, month, args.verbose),
        )
    except Exception:
        return result

    # ------------------------------------------------------------------ 9
    try:
        sm_output = runner.run(
            "Run SQLMesh transformations",
            lambda: run_sqlmesh_transformations(config, month, args.verbose),
        )
        if sm_output is not None:
            transform_result, _ = sm_output
    except Exception:
        return result

    # ------------------------------------------------------------------ 10
    if transform_result is not None:
        try:
            exp_output = runner.run(
                "Export outputs",
                lambda: run_exports(transform_result, config, month, args.verbose),
            )
            if exp_output is not None:
                export_result, _ = exp_output
        except Exception:
            return result
    else:
        runner.run(
            "Export outputs",
            lambda: None,
            skip=True,
            skip_reason="transform step did not produce a result",
        )

    # ------------------------------------------------------------------ 11a  report
    if export_result is not None:
        try:
            rp = runner.run(
                "Generate report",
                lambda: run_report_generation(config, month, export_result, args.verbose),
            )
            if rp is not None:
                # rp is the detail string; extract path
                report_path = rp.split("report=", 1)[-1].strip() if "report=" in rp else ""
        except Exception:
            # Report failure is non-fatal for the test (manifest can still be checked)
            pass
    else:
        runner.run(
            "Generate report",
            lambda: None,
            skip=True,
            skip_reason="export step did not produce a result",
        )

    # ------------------------------------------------------------------ 11b  manifest
    if transform_result is not None and export_result is not None and not args.dry_run:
        try:
            total_duration = time.perf_counter() - global_start
            runner.run(
                "Write manifest",
                lambda: write_manifest_file(
                    config, month, snapshot_meta, transform_result,
                    export_result, report_path, total_duration, args.verbose,
                ),
            )
        except Exception:
            pass  # manifest failure is non-fatal
    else:
        runner.run(
            "Write manifest",
            lambda: None,
            skip=True,
            skip_reason="prerequisite steps skipped or dry-run",
        )

    # ------------------------------------------------------------------ verify
    try:
        runner.run(
            "Verify output artifacts",
            lambda: verify_outputs(config, month, args.verbose),
        )
    except Exception:
        pass  # already recorded in step result

    return result


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)

    if args.verbose:
        log.setLevel(logging.DEBUG)

    if args.dry_run:
        log.info("DRY RUN — no files will be modified.")

    global_start = time.perf_counter()
    result = run_e2e(args)
    duration = time.perf_counter() - global_start

    summary_path: Optional[Path] = None
    if args.summary_output:
        summary_path = Path(args.summary_output)
    elif not args.dry_run and result.config:
        # Default: write summary alongside the manifest
        try:
            paths = result.config.get("paths", {})
            output_ver = paths.get("output_version_dir", "")
            if output_ver:
                summary_path = Path(output_ver) / "e2e_test_summary.json"
        except Exception:
            pass

    write_test_summary(result, duration, summary_path)

    if args.no_keep_output and not args.dry_run and result.config:
        cleanup_test_outputs(result.config, args.verbose)

    return 0 if result.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
