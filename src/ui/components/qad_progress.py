"""QAD download progress helper.

Returns a ``progress_callback`` compatible with
:func:`src.download.download_period` that drives an ``st.status`` container
with per-source progress lines.
"""
from __future__ import annotations

from typing import Callable

import streamlit as st


def with_qad_progress(status_container) -> Callable[[str, str, int, int], None]:
    """Build a progress callback bound to ``status_container``.

    Args:
        status_container: object returned by ``st.status(...)`` (supports
            ``.write()`` and ``.update()``).

    Returns:
        ``callback(source_key, status, idx, total)`` to be passed to
        :func:`src.download.download_period`.
    """

    def _callback(source_key: str, status: str, idx: int, total: int) -> None:
        if source_key == "__batch__":
            status_container.write(
                f"Starting download for {total} source(s) ..."
            )
            return
        if status == "downloaded":
            status_container.write(f"[{idx}/{total}] OK   {source_key}")
        elif status == "failed":
            status_container.write(f"[{idx}/{total}] FAIL {source_key}")
        elif status == "skipped_disabled":
            status_container.write(f"[{idx}/{total}] SKIP {source_key} (disabled)")
        else:
            status_container.write(f"[{idx}/{total}] {status} {source_key}")

    return _callback
