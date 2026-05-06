from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class ProcessResult:
    status: str  # "success" | "partial" | "skipped" | "failed"
    source_file: Path
    output_file: "Path | None"
    rows_processed: int = 0
    columns_anonymized: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    duration_seconds: float = 0.0


class BaseProcessor(ABC):
    """Abstract base for file-level anonymization processors."""

    def __init__(self, config, logger: logging.Logger) -> None:
        self._config = config
        self._logger = logger

    @abstractmethod
    def can_process(self, file_path: Path) -> bool:
        """Return True if this processor handles the given file."""

    @abstractmethod
    def process(self, source_file: Path, output_file: Path) -> ProcessResult:
        """Anonymize source_file and write result to output_file."""

    def _log_result(self, result: ProcessResult) -> None:
        self._logger.info("  Source   : %s", result.source_file.name)
        self._logger.info("  Output   : %s", result.output_file)
        self._logger.info("  Rows     : %d", result.rows_processed)
        self._logger.info("  Columns  : %s", ", ".join(result.columns_anonymized) or "none")
        self._logger.info("  Duration : %.2fs", result.duration_seconds)
        self._logger.info("  Status   : %s", result.status)
        for w in result.warnings:
            self._logger.warning("  WARN: %s", w)
        for e in result.errors:
            self._logger.error("  ERR:  %s", e)
