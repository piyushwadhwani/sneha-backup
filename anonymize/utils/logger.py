from __future__ import annotations

import logging
import sys
from pathlib import Path


def setup_anonymize_logger(log_dir: str, month_yyyymm: str) -> logging.Logger:
    log_path = Path(log_dir) / f"anonymize_{month_yyyymm}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    logger_name = f"anonymize.{month_yyyymm}"
    logger = logging.getLogger(logger_name)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    if logger.handlers:
        return logger

    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setLevel(logging.INFO)
    stream_handler.setFormatter(logging.Formatter("%(message)s"))

    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)
    return logger
