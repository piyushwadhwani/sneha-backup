from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import click
from colorama import Fore, Style, init

# ---------------------------------------------------------------------------
# Path bootstrap (supports both direct execution and package import)
# ---------------------------------------------------------------------------
if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from src.config_loader import ConfigError, load_settings
    from src.export import run_export
    from src.finalize import FinalizeError, run_clear_finalize, run_finalize
    from src.manifest import write_manifest
    from src.promote import PromoteError, run_promote
    from src.report import run_report
    from src.snapshot import SnapshotExistsError, run_snapshot
    from src.utils import format_table, list_finalized_months, setup_logger
    from src.validate import ValidationFailedError, ValidationRunner
    
    try:
        from src.run_sqlmesh import run_sqlmesh_transform as run_transform
    except ImportError as _sqlmesh_err:
        def run_transform(month, config):  # type: ignore[misc]
            raise RuntimeError(
                f"SQLMesh or its dependencies are not installed: {_sqlmesh_err}\n"
                "Run: pip install -r requirements.txt"
            )
else:
    from .config_loader import ConfigError, load_settings
    from .export import run_export
    from .finalize import FinalizeError, run_clear_finalize, run_finalize
    from .manifest import write_manifest
    from .promote import PromoteError, run_promote
    from .report import run_report
    from .snapshot import SnapshotExistsError, run_snapshot
    from .utils import format_table, list_finalized_months, setup_logger
    from .validate import ValidationFailedError, ValidationRunner

    try:
        from .run_sqlmesh import run_sqlmesh_transform as run_transform
    except ImportError as _sqlmesh_err:
        def run_transform(month, config):  # type: ignore[misc]
            raise RuntimeError(
                f"SQLMesh or its dependencies are not installed: {_sqlmesh_err}\n"
                "Run: pip install -r requirements.txt"
            )

init(autoreset=True)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

# ---------------------------------------------------------------------------
# Month helpers
# ---------------------------------------------------------------------------
_MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _month_label(yyyy_mm: str) -> str:
    try:
        return _MONTH_NAMES[int(yyyy_mm[5:7]) - 1]
    except (IndexError, ValueError):
        return yyyy_mm


# ---------------------------------------------------------------------------
# Core pipeline runner
# ---------------------------------------------------------------------------

def _run_pipeline_steps(month: str, config: dict, logger, skip_snapshot: bool = False, overwrite: bool = False):
    """Run the 6 pipeline steps after raw files are already present in raw data."""
    # Note: download (raw_temp population) is a separate pre-step.
    # Run 'python src/run.py download' or menu option 1 before this.
    start_time = time.time()
    total = 6
    ytd_warnings: list[str] = []

    def _step(n: int, label: str) -> None:
        print(Fore.CYAN + f"[{n}/{total}] {label}" + Style.RESET_ALL)
        logger.info("[%d/%d] %s", n, total, label)

    # Step 1: Snapshot
    _step(1, "Snapshotting mappings...")
    if skip_snapshot:
        snap_dir = Path(config["paths"]["snapshot_dir"])
        meta_file = snap_dir / "snapshot_meta.json"
        if meta_file.is_file():
            with meta_file.open("r", encoding="utf-8") as fh:
                snapshot_meta = json.load(fh)
            print("  Skipped (existing snapshot reused).")
        else:
            snapshot_meta = run_snapshot(month, config, overwrite=overwrite)
    else:
        snapshot_meta = run_snapshot(month, config, overwrite=overwrite)

    # Step 2: Validate
    _step(2, "Validating inputs...")
    runner = ValidationRunner(month, config)
    validation_report = runner.run()

    # Step 3: Transform
    _step(3, "Transforming data...")
    transform_result = run_transform(month, config)
    ytd_warnings.extend(transform_result.warnings)

    # Step 4: Export
    _step(4, "Exporting curated files...")
    export_result = run_export(transform_result, month, config)

    # Step 5: Report
    _step(5, "Building Excel report...")
    report_path = run_report(month, config, export_result)

    # Step 6: Manifest
    _step(6, "Writing manifest...")
    duration = time.time() - start_time
    manifest_path = write_manifest(
        month=month,
        config=config,
        snapshot_meta=snapshot_meta,
        validation_report=validation_report,
        transform_result=transform_result,
        export_result=export_result,
        report_path=report_path,
        duration_seconds=duration,
    )

    # Print YTD warnings if any
    ytd_warn_msgs = [w for w in ytd_warnings if "MISSING" in w or "finalized" in w.lower()]
    if ytd_warn_msgs:
        bar = "=" * 62
        print(Fore.YELLOW + Style.BRIGHT + bar)
        print(Fore.YELLOW + Style.BRIGHT + "  YTD WARNINGS")
        for msg in ytd_warn_msgs:
            print(Fore.YELLOW + f"  * {msg}")
        print(Fore.YELLOW + Style.BRIGHT + bar + Style.RESET_ALL)

    return report_path, manifest_path, duration


# ---------------------------------------------------------------------------
# Banner & menu display
# ---------------------------------------------------------------------------

def _read_promote_log(raw_month_dir: str) -> "dict | None":
    try:
        p = Path(raw_month_dir) / "promote_log.json"
        if p.is_file():
            with p.open("r", encoding="utf-8") as fh:
                entries = json.load(fh)
            if isinstance(entries, list) and entries:
                return entries[-1]
    except (json.JSONDecodeError, OSError):
        pass
    return None


def _read_last_manifest(output_month_dir: str) -> "dict | None":
    """Return the most recent report_meta.json for the current month."""
    p = Path(output_month_dir)
    if not p.exists():
        return None
    best_n = 0
    best_data: "dict | None" = None
    for vdir in p.iterdir():
        if not vdir.is_dir() or not vdir.name.startswith("v"):
            continue
        try:
            n = int(vdir.name[1:])
        except ValueError:
            continue
        meta_file = vdir / "report_meta.json"
        if meta_file.is_file() and n > best_n:
            try:
                with meta_file.open("r", encoding="utf-8") as fh:
                    best_data = json.load(fh)
                best_n = n
            except (json.JSONDecodeError, OSError):
                pass
    return best_data


def _raw_temp_status(config: dict) -> str:
    d = Path(config["paths"]["raw_temp_month_dir"])
    if not d.exists():
        return "No files found"
    filenames = [
        config["paths"]["revenue_filename"],
        config["paths"]["backlog_filename"],
        config["paths"]["gl_filename"],
    ]
    found = [d / f for f in filenames if (d / f).is_file()]
    if not found:
        return "No files found"
    from datetime import datetime as _dt
    latest_mtime = max(f.stat().st_mtime for f in found)
    ts = _dt.fromtimestamp(latest_mtime).strftime("%Y-%m-%d %H:%M")
    return f"{len(found)}/{len(filenames)} files  (last modified {ts})"


def _raw_status(config: dict) -> str:
    log = _read_promote_log(config["paths"]["raw_month_dir"])
    if log is None:
        return "Not promoted yet"
    return f"Promote #{log.get('promote_number', '?')}  at {log.get('promoted_at', '?')}"


def _last_run_status(config: dict) -> str:
    year, month_num = config["month"].split("-")
    output_month_dir = str(
        Path(config["paths"]["output_root"]) / year / month_num
    )
    manifest = _read_last_manifest(output_month_dir)
    if manifest is None:
        return "No runs yet"
    ver = manifest.get("run_version", "?")
    rev = manifest.get("control_totals", {}).get("month_revenue", 0)
    ytd = manifest.get("control_totals", {}).get("ytd_revenue", 0)
    return f"v{ver}  Revenue ${rev:,.0f}  YTD ${ytd:,.0f}"


def _finalized_status(config: dict) -> str:
    month = config["month"]
    ytd_start = config["paths"].get("ytd_start_month", f"{month[:4]}-01")
    finalized = set(list_finalized_months(config))

    year, month_num = month.split("-")
    sy, sm = int(ytd_start[:4]), int(ytd_start[5:7])
    ey, em = int(year), int(month_num)

    parts = []
    y, m = sy, sm
    while (y, m) <= (ey, em):
        label = _month_label(f"{y:04d}-{m:02d}")
        key = f"{y:04d}-{m:02d}"
        if key == month:
            parts.append(f"{label} \u2014")   # — current
        elif key in finalized:
            parts.append(f"{label} \u2713")   # ✓ finalized
        else:
            parts.append(f"{label} \u2717")   # ✗ missing
        m += 1
        if m > 12:
            m, y = 1, y + 1
    return "  ".join(parts)


def _print_banner(config: dict) -> None:
    company = config.get("company", "")
    month = config["month"]
    settings_path = "config/settings.xlsx"

    print()
    print(Style.BRIGHT + Fore.CYAN + "=" * 62 + Style.RESET_ALL)
    print(Style.BRIGHT + f"  Reporting Automation — {company}  ({month})" + Style.RESET_ALL)
    print(f"  Settings: {settings_path}")
    print(Style.BRIGHT + Fore.CYAN + "-" * 62 + Style.RESET_ALL)
    print(f"  Raw temp : {_raw_temp_status(config)}")
    print(f"  Raw data : {_raw_status(config)}")
    print(f"  Last run : {_last_run_status(config)}")
    print(f"  Finalized: {_finalized_status(config)}")
    dl_sources = config.get("download_sources", {})
    source_labels = []
    short = {"revenue": "rev", "order_backlog": "bkl", "gl_transactions": "gl"}
    for key, cfg in dl_sources.items():
        stype = cfg.get("source_type", "manual")
        enabled = cfg.get("enabled", False)
        label = f"{short.get(key, key)}:{stype}" + ("✓" if enabled else "-")
        source_labels.append(label)
    dl_status = "  ".join(source_labels) if source_labels else "not configured"
    print(f"  Sources:   {dl_status}")
    print(Style.BRIGHT + Fore.CYAN + "=" * 62 + Style.RESET_ALL)


def _print_menu() -> None:
    print()
    print("  1. Download raw data      (fetch files into raw_temp)")
    print("  2. Promote raw data       (raw_temp -> raw)")
    print("  3. Run full pipeline")
    print("  4. Finalize this month")
    print("  5. Validate inputs only")
    print("  6. Snapshot mappings only")
    print("  7. View run history")
    print("  8. Open output folder")
    print("  9. Change month")
    print("  10. Exit")
    print()
    print(Fore.CYAN + "  --- Tools ---" + Style.RESET_ALL)
    print("  11. Data Anonymization    (generate anonymized output files)")
    print()


# ---------------------------------------------------------------------------
# Menu action handlers
# ---------------------------------------------------------------------------

def _print_error(exc: Exception) -> None:
    print(Fore.RED + f"\nError: {exc}")


def _item_cost_keys(config: dict) -> list[str]:
    """Return all enabled download-source keys whose report_type is item_cost."""
    sources = config.get("download_sources", {})
    return [
        k for k, v in sources.items()
        if (v.get("options") or {}).get("report_type") == "item_cost"
    ]


def _menu_download(config: dict) -> None:
    from src.download import run_download

    month = config["month"]
    item_cost_keys = _item_cost_keys(config)

    print()
    print("  Download options")
    print("  1. All files")
    print("  2. Revenue only")
    print("  3. Order backlog only")
    print("  4. GL transactions only")
    print(f"  5. Item cost only  ({len(item_cost_keys)} source(s) configured)")
    print("  6. Run download test script")
    print("  7. Back")

    choice = input("\n  Select download option (1-7): ").strip()
    file_selection = {
        "1": None,
        "2": ["revenue"],
        "3": ["order_backlog"],
        "4": ["gl_transactions"],
        "5": item_cost_keys if item_cost_keys else [],
    }

    if choice == "7":
        return

    if choice == "5" and not item_cost_keys:
        print(Fore.YELLOW + "No item_cost sources configured in Download Sources sheet.")
        input("\n  Press Enter to return to menu.")
        return

    if choice == "6":
        test_choice = input(
            "  Test target (all/revenue/order_backlog/gl_transactions/item_cost): "
        ).strip().lower()
        test_files_map = {
            "all": [],
            "revenue": ["revenue"],
            "order_backlog": ["order_backlog"],
            "gl_transactions": ["gl_transactions"],
            "item_cost": item_cost_keys,
        }
        test_files = test_files_map.get(test_choice)
        if test_files is None:
            print(Fore.YELLOW + "Invalid test target. Returning to menu.")
            input("\n  Press Enter to return to menu.")
            return

        cmd = [sys.executable, "src/test_download.py", "--month", month]
        for selected in test_files:
            cmd.extend(["--file", selected])

        try:
            subprocess.run(cmd, check=False)
        except OSError as exc:
            _print_error(exc)
        input("\n  Press Enter to return to menu.")
        return

    files = file_selection.get(choice)
    if choice not in file_selection:
        print(Fore.YELLOW + "Invalid choice. Returning to menu.")
        input("\n  Press Enter to return to menu.")
        return

    try:
        summary = run_download(month, config, files=files)
        if summary.overall_status in ("complete", "partial"):
            again = input("\n  Download complete. Promote to raw now? (yes/no): ").strip()
            if again.lower() == "yes":
                _menu_promote(config)
    except Exception as exc:
        _print_error(exc)

    input("\n  Press Enter to return to menu.")

def _menu_promote(config: dict) -> None:
    month = config["month"]
    try:
        result = run_promote(month, config)
        if result.status == "promoted":
            answer = input(Fore.GREEN + "Promotion complete. Run full pipeline now? (yes/no): ").strip().lower()
            if answer == "yes":
                _menu_run(config)
        elif result.status == "no_change":
            answer = input("Nothing changed. Run pipeline anyway? (yes/no): ").strip().lower()
            if answer == "yes":
                _menu_run(config)
        # cancelled — just return to menu
    except PromoteError as exc:
        print(Fore.RED + f"\nPromote error: {exc}")
    except KeyboardInterrupt:
        print("\nCancelled.")


def _menu_run(config: dict) -> None:
    month = config["month"]
    paths = config["paths"]

    # Warn if not promoted
    promote_log = Path(paths["raw_month_dir"]) / "promote_log.json"
    if not promote_log.exists():
        print(Fore.YELLOW + "Warning: promote_log.json not found for this month.")
        print(Fore.YELLOW + "Raw data may not have been promoted yet.", end=" ")
        if input("Continue? (yes/no): ").strip().lower() != "yes":
            return

    try:
        logger = setup_logger(paths["log_path"])
        report_path, manifest_path, duration = _run_pipeline_steps(month, config, logger)
        print(Fore.GREEN + f"\nPipeline complete in {duration:.1f}s")
        print(Fore.GREEN + f"Report  : {report_path}")
        print(Fore.GREEN + f"Manifest: {manifest_path}")
    except ValidationFailedError as exc:
        print(Fore.RED + f"\nValidation failed with {len(exc.report.errors)} error(s). Fix inputs and retry.")
    except Exception as exc:
        print(Fore.RED + f"\nPipeline error: {exc}")
        print(Fore.RED + "Check logs/ for details.")


def _menu_finalize(config: dict) -> None:
    month = config["month"]
    try:
        result = run_finalize(month, config)
        if result.status == "finalized":
            print(Fore.GREEN + f"Finalized {month} successfully.")
        else:
            print("Finalization cancelled.")
    except FinalizeError as exc:
        print(Fore.RED + f"\nFinalize error: {exc}")
    except KeyboardInterrupt:
        print("\nCancelled.")


def _menu_validate(config: dict) -> None:
    month = config["month"]
    try:
        runner = ValidationRunner(month, config)
        report = runner.run()
        if report.passed:
            print(Fore.GREEN + "Validation passed.")
        else:
            print(Fore.RED + f"Validation failed: {len(report.errors)} error(s).")
    except ValidationFailedError as exc:
        print(Fore.RED + f"Validation failed: {len(exc.report.errors)} error(s).")
    except Exception as exc:
        print(Fore.RED + f"Validation error: {exc}")


def _menu_snapshot(config: dict) -> None:
    month = config["month"]
    try:
        run_snapshot(month, config, overwrite=False)
        print(Fore.GREEN + "Mapping snapshot complete.")
    except SnapshotExistsError as exc:
        print(Fore.YELLOW + str(exc))
        answer = input("Overwrite existing snapshot? (yes/no): ").strip().lower()
        if answer == "yes":
            try:
                run_snapshot(month, config, overwrite=True)
                print(Fore.GREEN + "Mapping snapshot complete (overwritten).")
            except Exception as exc2:
                print(Fore.RED + f"Snapshot error: {exc2}")
    except Exception as exc:
        print(Fore.RED + f"Snapshot error: {exc}")


def _menu_history(config: dict) -> None:
    month = config["month"]
    year, month_num = month.split("-")
    output_month_dir = (
        Path(config["paths"]["output_root"]) / year / month_num
    )
    rows = []
    if output_month_dir.exists():
        for vdir in sorted(output_month_dir.iterdir()):
            if not vdir.is_dir() or not vdir.name.startswith("v"):
                continue
            meta_file = vdir / "report_meta.json"
            if not meta_file.is_file():
                continue
            try:
                with meta_file.open("r", encoding="utf-8") as fh:
                    data = json.load(fh)
                ver = data.get("run_version", "?")
                ts = data.get("run_timestamp", "?")[:19]
                rev = data.get("control_totals", {}).get("month_revenue", 0)
                ytd = data.get("control_totals", {}).get("ytd_revenue", 0)
                prom = data.get("inputs", {}).get("promote_log", [])
                prom_num = prom[-1].get("promote_number", "?") if isinstance(prom, list) and prom else "?"
                rows.append([f"v{ver}", ts, f"{rev:,.0f}", f"{ytd:,.0f}", str(prom_num)])
            except (json.JSONDecodeError, OSError, TypeError):
                continue

    if rows:
        print(format_table(["Version", "Run At", "Revenue", "YTD Revenue", "Promote#"], rows))
    else:
        print(f"No run history found for {month}.")


def _menu_open_output(config: dict) -> None:
    output_dir = Path(config["paths"]["output_version_dir"])
    if not output_dir.exists():
        output_dir = Path(config["paths"]["output_root"])
    target = str(output_dir)
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", target])
        elif sys.platform == "win32":
            subprocess.Popen(["explorer", target])
        else:
            subprocess.Popen(["xdg-open", target])
        print(f"Opened: {target}")
    except OSError as exc:
        print(Fore.RED + f"Could not open folder: {exc}")


def _menu_anonymize(config: dict) -> None:
    """Launch the Data Anonymization tool (completely separate from the pipeline)."""
    month_yyyymm = config["month"].replace("-", "")  # YYYY-MM -> YYYYMM
    raw_temp_dir = config["paths"].get("raw_temp_month_dir", "")
    raw_dir = config["paths"].get("raw_month_dir", "")

    print()
    print(Fore.CYAN + "  Data Anonymization" + Style.RESET_ALL)
    print("  Generates anonymized copies of source files for non-production use.")
    print(f"  Output will be written to: data/anonymized_raw_temp/{month_yyyymm}/")
    print()
    print(f"  1. Anonymize files from raw_temp  ({raw_temp_dir})")
    print(f"  2. Anonymize files from raw        ({raw_dir})")
    print("  3. Enter custom source path")
    print("  4. Back")

    choice = input("\n  Select source (1-4): ").strip()
    if choice == "4":
        return
    if choice == "1":
        source_dir = raw_temp_dir
    elif choice == "2":
        source_dir = raw_dir
    elif choice == "3":
        source_dir = input("  Enter source directory path: ").strip()
    else:
        print(Fore.YELLOW + "  Invalid choice.")
        return

    if not source_dir:
        print(Fore.YELLOW + "  No source directory specified.")
        return

    overwrite_ans = input("  Overwrite existing anonymized files? (yes/no) [no]: ").strip().lower()
    overwrite = overwrite_ans == "yes"

    print()
    try:
        # Import lazily — anonymize package is completely independent
        import sys as _sys
        from pathlib import Path as _Path
        _repo_root = str(_Path(__file__).resolve().parent.parent)
        if _repo_root not in _sys.path:
            _sys.path.insert(0, _repo_root)

        from anonymize.config import AnonymizationConfig
        from anonymize.engine import AnonymizationEngine
        from anonymize.utils.logger import setup_anonymize_logger

        anon_config = AnonymizationConfig.default()
        anon_config.output.overwrite = overwrite

        logger = setup_anonymize_logger(anon_config.log_dir, month_yyyymm)
        engine = AnonymizationEngine(anon_config, logger)
        summary = engine.run(_Path(source_dir), month_yyyymm)

        if summary.overall_status == "no_files":
            print(Fore.YELLOW + f"  No files found in: {source_dir}")
        else:
            print()
            if summary.overall_status == "complete":
                print(Fore.GREEN + f"  Anonymization complete.")
            elif summary.overall_status == "partial":
                print(Fore.YELLOW + f"  Anonymization partial ({len(summary.failed)} file(s) failed).")
            else:
                print(Fore.RED + f"  Anonymization failed.")

            print(Fore.GREEN + f"  Output: {summary.output_dir}")
            print(f"  {len(summary.succeeded)} success  {len(summary.failed)} failed  {len(summary.skipped)} skipped")

    except ImportError as exc:
        print(Fore.RED + f"  Could not load anonymization package: {exc}")
        print(Fore.RED + "  Ensure the anonymize/ package exists at the project root.")
    except Exception as exc:
        print(Fore.RED + f"  Anonymization error: {exc}")

    input("\n  Press Enter to return to menu.")


def _menu_change_month(config: dict) -> None:
    settings = "config/settings.xlsx"
    print(f"Opening {settings}. Change the Report Month and save, then press Enter.")
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", settings])
        elif sys.platform == "win32":
            subprocess.Popen(["start", "", settings], shell=True)
        else:
            subprocess.Popen(["xdg-open", settings])
    except OSError as exc:
        print(Fore.YELLOW + f"Could not auto-open file: {exc}")
        print(f"Please open {settings} manually.")
    input("Press Enter when done...")
    # Config will be reloaded at the top of the menu loop


# ---------------------------------------------------------------------------
# Click group and commands
# ---------------------------------------------------------------------------

@click.group(invoke_without_command=True)
@click.pass_context
def cli(ctx: click.Context) -> None:
    """Reporting Automation pipeline. Run without a subcommand to open the interactive menu."""
    if ctx.invoked_subcommand is None:
        _cmd_menu.invoke(ctx)


@cli.command(name="menu")
def _cmd_menu() -> None:
    """Interactive menu (default)."""
    while True:
        try:
            config = load_settings()
        except ConfigError as exc:
            print(Fore.RED + f"Configuration error: {exc}")
            sys.exit(1)

        _print_banner(config)
        _print_menu()

        try:
            choice = input("Enter choice (1-11): ").strip()
        except (KeyboardInterrupt, EOFError):
            print()
            break

        if choice == "1":
            _menu_download(config)
        elif choice == "2":
            _menu_promote(config)
        elif choice == "3":
            _menu_run(config)
        elif choice == "4":
            _menu_finalize(config)
        elif choice == "5":
            _menu_validate(config)
        elif choice == "6":
            _menu_snapshot(config)
        elif choice == "7":
            _menu_history(config)
        elif choice == "8":
            _menu_open_output(config)
        elif choice == "9":
            _menu_change_month(config)
        elif choice == "10":
            break
        elif choice == "11":
            _menu_anonymize(config)
        else:
            print(Fore.YELLOW + "Invalid choice. Enter a number from 1 to 11.")


@cli.command(name="download")
@click.option("--month", required=False, help="Report month in YYYY-MM format.")
@click.option(
    "--file",
    "files",
    multiple=True,
    help=(
        "Download specific source key(s) only. Repeat for multiple. "
        "Use any key from the Download Sources sheet, e.g. --file revenue "
        "--file itemcost_hsiochn. Omit to download all enabled sources."
    ),
)
def _cmd_download(month: str | None, files: tuple[str, ...]) -> None:
    """Download raw files from configured sources into raw_temp."""
    from src.download import patch_download_month_paths, run_download

    try:
        config = load_settings()
        if month:
            patch_download_month_paths(config, month)
        summary = run_download(
            config["month"],
            config,
            files=list(files) if files else None,
        )
        click.echo(f"\nDownload complete. Status: {summary.overall_status}")
        if summary.overall_status != "failed":
            click.echo(f"Next: python src/run.py promote --month {config['month']}")
    except ConfigError as exc:
        print(Fore.RED + f"Error: {exc}")
        sys.exit(1)
    except Exception as exc:
        print(Fore.RED + f"Download error: {exc}")
        sys.exit(1)


@cli.command(name="run")
@click.option("--month", required=True, help="Report month in YYYY-MM format.")
@click.option("--version", "run_version", default=None, type=int, help="Force a specific run version.")
@click.option("--skip-snapshot", is_flag=True, default=False, help="Reuse existing mapping snapshot.")
@click.option("--overwrite", is_flag=True, default=False, help="Overwrite existing mapping snapshot if present.")
@click.option("--force", is_flag=True, default=False, help="Bypass version conflict checks.")
def _cmd_run(month: str, run_version: "int | None", skip_snapshot: bool, overwrite: bool, force: bool) -> None:
    """Run the full pipeline for a given month."""
    try:
        config = load_settings()
        config["month"] = month
        if run_version is not None:
            config["run_version"] = run_version
            _patch_version_paths(config, run_version)
        logger = setup_logger(config["paths"]["log_path"])
        report_path, manifest_path, duration = _run_pipeline_steps(
            month, config, logger, skip_snapshot=skip_snapshot, overwrite=overwrite
        )
        print(Fore.GREEN + f"\nDone in {duration:.1f}s")
        print(Fore.GREEN + f"Report  : {report_path}")
        print(Fore.GREEN + f"Manifest: {manifest_path}")
    except (ConfigError, PromoteError, FinalizeError) as exc:
        print(Fore.RED + f"Error: {exc}")
        sys.exit(1)
    except ValidationFailedError as exc:
        print(Fore.RED + f"Validation failed ({len(exc.report.errors)} error(s)).")
        sys.exit(1)
    except Exception as exc:
        print(Fore.RED + f"Pipeline error: {exc}")
        sys.exit(1)


@cli.command(name="validate")
@click.option("--month", required=True, help="Report month in YYYY-MM format.")
def _cmd_validate(month: str) -> None:
    """Validate inputs for a given month without running the full pipeline."""
    try:
        config = load_settings()
        config["month"] = month
        runner = ValidationRunner(month, config)
        report = runner.run()
        if report.passed:
            print(Fore.GREEN + "Validation passed.")
        else:
            print(Fore.RED + f"Validation failed: {len(report.errors)} error(s).")
            sys.exit(1)
    except ValidationFailedError as exc:
        print(Fore.RED + f"Validation failed: {len(exc.report.errors)} error(s).")
        sys.exit(1)
    except ConfigError as exc:
        print(Fore.RED + f"Error: {exc}")
        sys.exit(1)


@cli.command(name="snapshot")
@click.option("--month", required=True, help="Report month in YYYY-MM format.")
@click.option("--overwrite", is_flag=True, default=False, help="Overwrite existing snapshot if present.")
def _cmd_snapshot(month: str, overwrite: bool) -> None:
    """Snapshot mapping files for a given month."""
    try:
        config = load_settings()
        config["month"] = month
        run_snapshot(month, config, overwrite=overwrite)
        print(Fore.GREEN + "Snapshot complete.")
    except SnapshotExistsError as exc:
        print(Fore.YELLOW + str(exc))
        sys.exit(1)
    except ConfigError as exc:
        print(Fore.RED + f"Error: {exc}")
        sys.exit(1)


@cli.command(name="promote")
@click.option("--month", required=True, help="Report month in YYYY-MM format.")
@click.option("--force", is_flag=True, default=False, help="Skip diff check and confirmation prompt.")
def _cmd_promote(month: str, force: bool) -> None:
    """Promote raw temp files to the raw data directory."""
    try:
        config = load_settings()
        config["month"] = month
        result = run_promote(month, config, force=force)
        print(Fore.GREEN + f"Status: {result.status}")
    except PromoteError as exc:
        print(Fore.RED + f"Error: {exc}")
        sys.exit(1)
    except ConfigError as exc:
        print(Fore.RED + f"Error: {exc}")
        sys.exit(1)


@cli.command(name="finalize")
@click.option("--month", required=True, help="Report month in YYYY-MM format.")
@click.option("--force", is_flag=True, default=False, help="Re-finalize even if already finalized.")
def _cmd_finalize(month: str, force: bool) -> None:
    """Finalize the curated output for a given month."""
    try:
        config = load_settings()
        config["month"] = month
        result = run_finalize(month, config, force=force)
        print(Fore.GREEN + f"Status: {result.status}")
    except FinalizeError as exc:
        print(Fore.RED + f"Error: {exc}")
        sys.exit(1)
    except ConfigError as exc:
        print(Fore.RED + f"Error: {exc}")
        sys.exit(1)


@cli.command(name="unfinalize")
@click.option("--month", required=True, help="Report month in YYYY-MM format.")
@click.option("--yes", "confirmed", is_flag=True, default=False, help="Skip confirmation prompt.")
def _cmd_unfinalize(month: str, confirmed: bool) -> None:
    """Remove finalized data for a month, reverting it to un-finalized state."""
    try:
        config = load_settings()
        config["month"] = month
        if not confirmed:
            fin_dir = config["paths"]["finalized_month_dir"]
            answer = input(
                f"This will delete {fin_dir}. Continue? (yes/no): "
            ).strip().lower()
            if answer != "yes":
                print("Cancelled.")
                return
        result = run_clear_finalize(month, config)
        print(Fore.GREEN + f"Finalization cleared for {month} ({result['files_removed']} file(s) removed).")
        print(Fore.YELLOW + "Rebuild the reporting DB to reflect this change: python src/run.py rebuild-db")
    except FinalizeError as exc:
        print(Fore.RED + f"Error: {exc}")
        sys.exit(1)
    except ConfigError as exc:
        print(Fore.RED + f"Error: {exc}")
        sys.exit(1)


@cli.command(name="rerun")
@click.option("--month", required=True, help="Report month in YYYY-MM format.")
def _cmd_rerun(month: str) -> None:
    """Re-run the pipeline for a month, auto-incrementing the version."""
    try:
        config = load_settings()
        config["month"] = month
        # load_settings already auto-increments the version
        logger = setup_logger(config["paths"]["log_path"])
        report_path, manifest_path, duration = _run_pipeline_steps(month, config, logger)
        print(Fore.GREEN + f"\nRe-run complete in {duration:.1f}s  (v{config['run_version']})")
        print(Fore.GREEN + f"Report  : {report_path}")
        print(Fore.GREEN + f"Manifest: {manifest_path}")
    except (ConfigError, PromoteError, FinalizeError) as exc:
        print(Fore.RED + f"Error: {exc}")
        sys.exit(1)
    except ValidationFailedError as exc:
        print(Fore.RED + f"Validation failed ({len(exc.report.errors)} error(s)).")
        sys.exit(1)
    except Exception as exc:
        print(Fore.RED + f"Pipeline error: {exc}")
        sys.exit(1)


@cli.command(name="report")
@click.option("--month", required=True, help="Report month in YYYY-MM format.")
@click.option("--version", "run_version", default=None, type=int,
              help="Pin a specific run version (default: latest existing).")
@click.option("--no-db-refresh", is_flag=True, default=False,
              help="Skip rebuilding reporting.db for this month.")
@click.option("--include", "includes", multiple=True,
              type=click.Choice(["financial", "customer_con", "curated_revenue"]),
              help="Which report(s) to generate. Repeatable; defaults to financial only.")
def _cmd_report(month: str, run_version: "int | None", no_db_refresh: bool,
                includes: tuple[str, ...]) -> None:
    """Generate one or more monthly Excel reports (no full pipeline)."""
    from src.report import run_excel_report

    include_list = list(includes) if includes else None
    try:
        result = run_excel_report(
            month,
            refresh_db=not no_db_refresh,
            run_version=run_version,
            include=include_list,
        )
        if isinstance(result, dict):
            any_failed = False
            print(Fore.GREEN + "Reports:")
            for key, path in result.items():
                if str(path).startswith("ERROR:"):
                    any_failed = True
                    print(Fore.RED + f"  {key}: {path}")
                else:
                    print(Fore.GREEN + f"  {key}: {path}")
            if any_failed:
                sys.exit(1)
        else:
            print(Fore.GREEN + f"Report generated: {result}")
    except (ConfigError, ValueError, FileNotFoundError) as exc:
        print(Fore.RED + f"Error: {exc}")
        sys.exit(1)
    except Exception as exc:
        print(Fore.RED + f"Report error: {exc}")
        sys.exit(1)


@cli.command(name="rebuild-db")
@click.option("--month", default=None, help="Only refresh this month (YYYY-MM). Omit for full rebuild.")
def _cmd_rebuild_db(month: "str | None") -> None:
    """Rebuild reporting.db (full or per-month)."""
    from src.reporting_db import build_reporting_db

    try:
        config = load_settings()
        include = [month] if month else None
        build_reporting_db(config, include_months=include)
        print(Fore.GREEN + "reporting.db updated.")
    except ConfigError as exc:
        print(Fore.RED + f"Config error: {exc}")
        sys.exit(1)


@cli.command(name="status")
@click.option("--month", required=True, help="Report month in YYYY-MM format.")
def _cmd_status(month: str) -> None:
    """Print the run history table for a given month."""
    try:
        config = load_settings()
        config["month"] = month
        _menu_history(config)
    except ConfigError as exc:
        print(Fore.RED + f"Error: {exc}")
        sys.exit(1)


# ---------------------------------------------------------------------------
# Config inspection commands
# ---------------------------------------------------------------------------

@cli.group(name="config")
def _cmd_config_group() -> None:
    """Inspect, validate, and debug the pipeline configuration."""


@_cmd_config_group.command(name="validate")
@click.option("--file", "settings_file", default="config/settings.xlsx",
              show_default=True, help="Path to settings.xlsx or settings.yaml.")
def _cmd_config_validate(settings_file: str) -> None:
    """
    Validate the pipeline configuration and report all errors.

    Exits 0 if the config is valid, 1 if there are errors.
    Use this before running the pipeline to catch configuration problems early.
    """
    from src.config import (
        ConfigError as _ConfigError,
        load_config,
        load_config_from_yaml,
        validate_config,
    )

    path = Path(settings_file)
    try:
        if path.suffix.lower() in {".yaml", ".yml"}:
            cfg = load_config_from_yaml(path)
        else:
            cfg = load_config(path)

        errors = validate_config(cfg)
        if errors:
            print(Fore.RED + f"Config has {len(errors)} error(s):")
            for err in errors:
                print(Fore.RED + f"  • {err}")
            sys.exit(1)
        else:
            print(Fore.GREEN + f"Config is valid. Month: {cfg.month}  Version: v{cfg.run_version}")
            print(Fore.GREEN + f"  FX rate       : {cfg.transform.fx_rate}")
            print(Fore.GREEN + f"  Data sheet    : {cfg.transform.excel_data_sheet}")
    except _ConfigError as exc:
        print(Fore.RED + f"Config error: {exc}")
        sys.exit(1)
    except Exception as exc:
        print(Fore.RED + f"Unexpected error: {exc}")
        sys.exit(1)


@_cmd_config_group.command(name="show")
@click.option("--file", "settings_file", default="config/settings.xlsx",
              show_default=True, help="Path to settings.xlsx or settings.yaml.")
def _cmd_config_show(settings_file: str) -> None:
    """
    Print the fully resolved pipeline configuration.

    Shows all paths, thresholds, transform parameters, and cumulative settings
    as they will be used by the pipeline. Useful for debugging path issues.
    """
    from src.config import (
        ConfigError as _ConfigError,
        load_config,
        load_config_from_yaml,
        render_config,
    )

    path = Path(settings_file)
    try:
        if path.suffix.lower() in {".yaml", ".yml"}:
            cfg = load_config_from_yaml(path)
        else:
            cfg = load_config(path)
        print(render_config(cfg))
    except _ConfigError as exc:
        print(Fore.RED + f"Config error: {exc}")
        sys.exit(1)
    except Exception as exc:
        print(Fore.RED + f"Unexpected error: {exc}")
        sys.exit(1)


@cli.command(name="anonymize")
@click.option("--month", required=False, help="Month in YYYY-MM format (defaults to config month).")
@click.option("--source", required=False, help="Source directory. Defaults to raw_temp for the month.")
@click.option("--overwrite", is_flag=True, default=False, help="Overwrite existing anonymized files.")
def _cmd_anonymize(month: "str | None", source: "str | None", overwrite: bool) -> None:
    """Generate anonymized copies of source files for non-production use."""
    import sys as _sys
    from pathlib import Path as _Path

    _repo_root = str(_Path(__file__).resolve().parent.parent)
    if _repo_root not in _sys.path:
        _sys.path.insert(0, _repo_root)

    try:
        from anonymize.config import AnonymizationConfig
        from anonymize.engine import AnonymizationEngine
        from anonymize.utils.logger import setup_anonymize_logger
    except ImportError as exc:
        print(Fore.RED + f"Error: could not import anonymize package — {exc}")
        sys.exit(1)

    try:
        config = load_settings()
    except ConfigError as exc:
        print(Fore.RED + f"Config error: {exc}")
        sys.exit(1)

    effective_month = month or config["month"]
    month_yyyymm = effective_month.replace("-", "")
    source_dir = _Path(source) if source else _Path(config["paths"]["raw_temp_month_dir"])

    anon_config = AnonymizationConfig.default()
    anon_config.output.overwrite = overwrite

    logger = setup_anonymize_logger(anon_config.log_dir, month_yyyymm)
    engine = AnonymizationEngine(anon_config, logger)
    summary = engine.run(source_dir, month_yyyymm)

    click.echo(f"\nStatus : {summary.overall_status}")
    click.echo(f"Output : {summary.output_dir}")
    click.echo(f"Files  : {len(summary.succeeded)} success  {len(summary.failed)} failed  {len(summary.skipped)} skipped")

    if summary.failed:
        sys.exit(1)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _patch_version_paths(config: dict, run_version: int) -> None:
    """Re-derive version-scoped paths after a manual version override."""
    paths = config["paths"]
    year, month_num = config["month"].split("-")
    output_root = Path(paths["output_root"])
    curated_root = Path(paths["curated_root"])
    curated_readable_root = Path(paths.get("curated_readable_root", "data/curated_readable"))

    paths["curated_version_dir"] = str(curated_root / year / month_num / f"v{run_version}")
    paths["readable_version_dir"] = str(curated_readable_root / year / month_num / f"v{run_version}")
    paths["output_version_dir"] = str(output_root / year / month_num / f"v{run_version}")
    paths["log_path"] = str(Path("logs") / year / month_num / f"v{run_version}_run.log")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main(argv: "list[str] | None" = None) -> int:
    # Default to menu when called with no subcommand
    args = argv if argv is not None else sys.argv[1:]
    known_commands = {
        "run",
        "validate",
        "snapshot",
        "download",
        "promote",
        "finalize",
        "unfinalize",
        "rerun",
        "status",
        "menu",
        "config",
        "anonymize",
        "report",
        "rebuild-db",
    }
    if not args or args[0] not in known_commands:
        args = ["menu"] + [a for a in args if a not in {"--help", "-h"}]
    try:
        cli(args, standalone_mode=False)
        return 0
    except SystemExit as exc:
        return int(exc.code) if exc.code is not None else 0
    except (ConfigError, PromoteError, FinalizeError) as exc:
        print(Fore.RED + f"Error: {exc}")
        return 1
    except Exception as exc:
        print(Fore.RED + f"Unexpected error: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())