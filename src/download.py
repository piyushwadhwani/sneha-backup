"""
Phase 7 — Download entry point.

`download_period(period, config, credentials, ...)` is the single function the
UI and CLI use to fetch QAD raw files for a reporting period.  It iterates
over the enabled `download_sources` entries in the active PipelineConfig,
delegates to the appropriate QAD downloader (currently always
`QADReportDownloader`), writes the resulting files directly into
`data/raw/{YYYY}/{MM}/`, and records one `audit_run` row of
`run_type='download'` for the entire batch.

Credentials policy
------------------
The caller must collect the QAD password (env-var fallback OK) and the
one-time TOTP code.  No GUI prompt is shown from this module — stdin is
only used by the CLI wrapper at the bottom of this file when invoked
directly (`python -m src.download ...`).

Architecture
------------
* `data/raw/{YYYY}/{MM}/` is the canonical raw destination — the legacy
  per-month staging folder has been retired.
* Each enabled download source becomes one `DownloadConfig`, with
  `dest_dir` set to the period's raw month directory derived from
  `config.paths['raw_month_dir']`.
* `progress_callback(source_key, status, current_idx, total)` is called
  before and after each source download, so the UI can drive an
  `st.status()` widget.  Status strings are `'starting'`, `'downloaded'`,
  `'failed'`, `'skipped_disabled'`.
* On exit, one `audit_run` row is inserted summarising the batch.
"""
from __future__ import annotations

import argparse
import getpass
import json
import logging
import os
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable

# Allow `python src/download.py` as well as `python -m src.download`.
if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.download_contracts import DownloadConfig, DownloadResult
from src.downloaders.qad import QADReportDownloader

LOGGER = logging.getLogger(__name__)

ProgressCallback = Callable[[str, str, int, int], None]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def download_period(
    period: str,
    config,
    credentials: dict,
    *,
    sources: list[str] | None = None,
    progress_callback: ProgressCallback | None = None,
) -> dict[str, DownloadResult]:
    """
    Download every enabled QAD source for ``period`` into
    ``data/raw/{YYYY}/{MM}/``.

    Args:
        period:    Reporting month in 'YYYY-MM' format.
        config:    Loaded PipelineConfig (or any object/dict exposing
                   ``paths['raw_month_dir']`` and ``download_sources``).
        credentials: Dict with keys 'password' (str, may be '' to fall back
                   to QAD_PASSWORD env var) and 'totp' (str, required).
        sources:   Optional list of source_keys to restrict the batch.  Keys
                   not present in ``config.download_sources`` are ignored
                   with a warning.  None = every enabled source.
        progress_callback: Callable ``(source_key, status, idx, total)``
                   invoked before each source starts (``status='starting'``)
                   and after it completes (``status=DownloadResult.status``).
                   Indices are 1-based.

    Returns:
        Dict mapping source_key -> DownloadResult.

    Side effects:
        * Writes files to ``data/raw/{YYYY}/{MM}/``.
        * Writes ``download_log.json`` next to those files.
        * Writes one row to ``audit_run`` with ``run_type='download'``.
    """
    cfg_dict = _to_cfg_dict(config)
    paths = cfg_dict.get("paths", {}) or {}
    raw_month_dir = paths.get("raw_month_dir")
    if not raw_month_dir:
        # Recompute from raw_root + period when the config wasn't loaded with
        # a report_month override.
        raw_root = Path(paths.get("raw_root", "data/raw"))
        year, month = period.split("-")
        raw_month_dir = str(raw_root / year / month)
    dest_root = Path(raw_month_dir)
    dest_root.mkdir(parents=True, exist_ok=True)

    download_sources: dict[str, dict] = cfg_dict.get("download_sources", {}) or {}
    enabled_keys = [
        key
        for key, src in download_sources.items()
        if bool(src.get("enabled"))
        and str(src.get("source_type", "")).lower() == "qad_report"
    ]
    if sources is not None:
        # Honour the caller's order; drop unknown keys with a warning.
        wanted = []
        for key in sources:
            if key not in download_sources:
                LOGGER.warning("download_period: unknown source key %r — skipped.", key)
                continue
            if str(download_sources[key].get("source_type", "")).lower() != "qad_report":
                LOGGER.warning(
                    "download_period: source %r has source_type=%r — "
                    "only 'qad_report' is supported in Phase 7. Skipped.",
                    key, download_sources[key].get("source_type"),
                )
                continue
            wanted.append(key)
        target_keys = wanted
    else:
        target_keys = enabled_keys

    total = len(target_keys)
    results: dict[str, DownloadResult] = {}

    # No work to do — still log an audit_run row so the UI sees the action.
    if total == 0:
        LOGGER.info("download_period: no enabled qad_report sources for %s.", period)
        _write_audit_run(period, results, started_at=datetime.now())
        return results

    # Build DownloadConfigs.
    configs: list[DownloadConfig] = []
    for key in target_keys:
        src = download_sources[key] or {}
        dest_filename = (src.get("options", {}) or {}).get("dest_filename") \
            or src.get("dest_filename") \
            or f"{key}.xlsx"
        configs.append(
            DownloadConfig(
                file_key=key,
                dest_filename=str(dest_filename),
                dest_dir=str(dest_root),
                source_type=str(src.get("source_type") or "qad_report"),
                enabled=bool(src.get("enabled", True)),
                host=str(src.get("host") or ""),
                port=src.get("port"),
                username=str(src.get("username") or ""),
                password_env=str(src.get("password_env") or ""),
                remote_path=str(src.get("remote_path") or ""),
                filename_pattern=str(src.get("filename_pattern") or ""),
                timeout_seconds=int(src.get("timeout_seconds") or 120),
                options=dict(src.get("options") or {}),
            )
        )

    started_at = datetime.now()

    # The progress callback wants to fire once per source.  QADReportDownloader
    # processes the full batch inside a single Playwright context — we don't
    # get per-file callbacks from inside it.  So we fire 'starting' for ALL
    # keys upfront (the bulk progress UX), then fire the per-key completion
    # once results come back.  If the UI wants finer granularity in future,
    # we'd need to push a callback hook into QADReportDownloader.download_many.
    if progress_callback is not None:
        try:
            progress_callback("__batch__", "starting", 0, total)
        except Exception:  # pragma: no cover — callback failure must not crash
            LOGGER.exception("progress_callback failed at batch start")

    # Lazy load qad_settings — defaults to config/settings.xlsx.
    from src.downloaders.qad.settings import load_qad_settings
    qad_settings = load_qad_settings()

    # Resolve password override: explicit field > env var.
    pwd = (credentials or {}).get("password") or ""
    if not pwd:
        pwd = os.environ.get("QAD_PASSWORD", "")
    creds = {
        "password": pwd,
        "totp": (credentials or {}).get("totp") or "",
    }

    try:
        batch_results = QADReportDownloader.download_many(
            configs,
            month=period,
            qad_settings=qad_settings,
            credentials=creds,
        )
    except Exception as exc:  # pragma: no cover — defensive
        LOGGER.exception("QADReportDownloader.download_many crashed")
        # Convert into a per-key failed result so the caller sees something.
        batch_results = []
        for cfg in configs:
            batch_results.append(
                DownloadResult(
                    file_key=cfg.file_key,
                    dest_filename=cfg.dest_filename,
                    status="failed",
                    source_type=cfg.source_type,
                    dest_path=str(Path(cfg.dest_dir) / cfg.dest_filename),
                    size_bytes=None,
                    sha256=None,
                    duration_seconds=0.0,
                    error=str(exc),
                )
            )

    for idx, res in enumerate(batch_results, start=1):
        results[res.file_key] = res
        if progress_callback is not None:
            try:
                progress_callback(res.file_key, res.status, idx, total)
            except Exception:
                LOGGER.exception("progress_callback failed for %s", res.file_key)

    # Persist a flat download_log.json next to the files.
    log_path = dest_root / "download_log.json"
    try:
        log_data = {
            "period": period,
            "download_timestamp": started_at.isoformat(),
            "files": {
                key: {
                    "status": r.status,
                    "source_type": r.source_type,
                    "dest_path": r.dest_path,
                    "size_bytes": r.size_bytes,
                    "sha256": r.sha256,
                    "duration_seconds": r.duration_seconds,
                    "error": r.error,
                    "note": r.note,
                }
                for key, r in results.items()
            },
        }
        log_path.write_text(json.dumps(log_data, indent=2), encoding="utf-8")
    except OSError as exc:
        LOGGER.warning("Could not write %s: %s", log_path, exc)

    _write_audit_run(period, results, started_at=started_at)
    return results


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _to_cfg_dict(config) -> dict:
    """Accept either a PipelineConfig or a dict."""
    if hasattr(config, "to_dict"):
        return config.to_dict()
    if isinstance(config, dict):
        return config
    raise TypeError(
        f"config must be PipelineConfig or dict; got {type(config).__name__}"
    )


def _write_audit_run(
    period: str,
    results: dict[str, DownloadResult],
    *,
    started_at: datetime,
) -> None:
    """Persist a single audit_run row of run_type='download'."""
    try:
        from src import warehouse
    except Exception as exc:  # pragma: no cover
        LOGGER.warning("audit_run write skipped (warehouse import failed: %s)", exc)
        return

    run_id = str(uuid.uuid4())
    ended_at = datetime.now()
    inserted = sum(1 for r in results.values() if r.status == "downloaded")
    failed = sum(1 for r in results.values() if r.status == "failed")
    sha_map = {
        k: r.sha256 for k, r in results.items() if r.sha256
    }
    notes = (
        f"period={period}; total={len(results)}; downloaded={inserted}; "
        f"failed={failed}"
    )

    try:
        with warehouse.connect() as conn:
            warehouse.init_schema(conn)
            conn.execute(
                "INSERT INTO audit_run (run_id, report_period, run_type, "
                "started_at, ended_at, rows_deleted, rows_inserted, "
                "sha256_inputs_json, notes) "
                "VALUES (?, ?, 'download', ?, ?, 0, ?, ?, ?)",
                [
                    run_id,
                    period,
                    started_at,
                    ended_at,
                    inserted,
                    json.dumps(sha_map, sort_keys=True),
                    notes,
                ],
            )
    except Exception as exc:
        LOGGER.warning("audit_run write failed for %s: %s", period, exc)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.download",
        description=(
            "Download QAD raw files for a reporting period directly into "
            "data/raw/{YYYY}/{MM}/."
        ),
    )
    parser.add_argument("period", help="Reporting month in YYYY-MM format.")
    parser.add_argument(
        "--sources",
        default=None,
        help="Comma-separated list of source keys (default: all enabled).",
    )
    parser.add_argument(
        "--settings",
        default="config/settings.xlsx",
        help="Path to settings.xlsx (default: config/settings.xlsx).",
    )

    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    from src.config import load_config
    cfg = load_config(settings_path=args.settings, report_month=args.period)

    pwd = os.environ.get("QAD_PASSWORD", "")
    if not pwd:
        pwd = getpass.getpass("QAD password: ")
    totp = input("QAD one-time TOTP code: ").strip()

    sources = (
        [s.strip() for s in args.sources.split(",") if s.strip()]
        if args.sources
        else None
    )

    def _cli_progress(key: str, status: str, idx: int, total: int) -> None:
        if key == "__batch__":
            print(f"[download] starting batch ({total} source(s)) ...", flush=True)
            return
        prefix = "  OK" if status == "downloaded" else f"  {status.upper()}"
        print(f"{prefix}  {idx}/{total}  {key}", flush=True)

    t0 = time.time()
    results = download_period(
        args.period,
        cfg,
        {"password": pwd, "totp": totp},
        sources=sources,
        progress_callback=_cli_progress,
    )

    elapsed = time.time() - t0
    ok = sum(1 for r in results.values() if r.status == "downloaded")
    failed = sum(1 for r in results.values() if r.status == "failed")
    print(
        f"\n[download] period={args.period} total={len(results)} "
        f"ok={ok} failed={failed} elapsed={elapsed:.1f}s",
        flush=True,
    )
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(_cli())
