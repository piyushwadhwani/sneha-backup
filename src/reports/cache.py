"""
xlsx cache for report outputs.

Keyed by ``(report_id, params_sha[:12], model_sha[:12])``.  Cache is purely
on-disk under ``data/exports/cache/`` — the directory is gitignored.

Invariant: only xlsx bytes are cached.  The preview DataFrame in the runner
is always re-queried from the warehouse so the user sees live data even on
cache hits.  This keeps the cache safe to share across users.
"""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
CACHE_DIR = _REPO_ROOT / "data" / "exports" / "cache"


def _params_sha(params: dict) -> str:
    """Stable SHA of params dict — sort_keys=True for determinism."""
    canonical = json.dumps(params or {}, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def cache_path(report_id: str, params: dict, model_sha: str) -> Path:
    """Return the absolute path of the cache entry for this combo."""
    p_sha = _params_sha(params)[:12]
    m_sha = (model_sha or "nomodel")[:12]
    return CACHE_DIR / f"{report_id}__{p_sha}__{m_sha}.xlsx"


def is_cached(report_id: str, params: dict, model_sha: str) -> bool:
    return cache_path(report_id, params, model_sha).exists()


def read(report_id: str, params: dict, model_sha: str) -> bytes | None:
    p = cache_path(report_id, params, model_sha)
    if not p.exists():
        return None
    try:
        return p.read_bytes()
    except Exception as exc:
        logger.warning("cache read failed for %s: %s", p, exc)
        return None


def write(report_id: str, params: dict, model_sha: str, data: bytes) -> Path:
    p = cache_path(report_id, params, model_sha)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


def model_sha_for(sqlmesh_model: str) -> str:
    """Compute a stable SHA for the model definition.

    Tries SQLMesh's snapshot fingerprint first; falls back to hashing the
    raw .sql text under ``src/sqlmesh_project/models/`` if the SQLMesh API
    isn't readily available.

    Returns a hex string (truncated to 12 chars at call sites).
    """
    # Strategy: hash the SQL text of the matching model file by name.
    # Model name like 'main.report_revenue_summary' -> file
    # src/sqlmesh_project/models/**/report_revenue_summary.sql.
    short = sqlmesh_model.split(".")[-1]
    models_dir = _REPO_ROOT / "src" / "sqlmesh_project" / "models"
    for path in models_dir.rglob(f"{short}.sql"):
        try:
            return hashlib.sha256(path.read_bytes()).hexdigest()
        except Exception:
            continue
    # Fallback: hash the model name itself so the cache key is stable.
    return hashlib.sha256(sqlmesh_model.encode("utf-8")).hexdigest()


def clear_for_report(report_id: str) -> int:
    """Delete every cache entry for `report_id`.  Returns count deleted."""
    n = 0
    if not CACHE_DIR.exists():
        return 0
    for p in CACHE_DIR.glob(f"{report_id}__*.xlsx"):
        try:
            p.unlink()
            n += 1
        except Exception:
            pass
    return n
