from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

from anonymize.config import AnonymizationConfig
from anonymize.processors.base import BaseProcessor, ProcessResult
from anonymize.processors.cost_set_processor import CostSetProcessor
from anonymize.processors.invoice_processor import InvoiceProcessor


@dataclass
class AnonymizationSummary:
    month: str
    output_dir: Path
    results: list[ProcessResult] = field(default_factory=list)
    total_duration: float = 0.0

    @property
    def succeeded(self) -> list[ProcessResult]:
        return [r for r in self.results if r.status == "success"]

    @property
    def failed(self) -> list[ProcessResult]:
        return [r for r in self.results if r.status == "failed"]

    @property
    def skipped(self) -> list[ProcessResult]:
        return [r for r in self.results if r.status == "skipped"]

    @property
    def overall_status(self) -> str:
        if not self.results:
            return "no_files"
        if all(r.status in {"success", "skipped"} for r in self.results):
            return "complete"
        if any(r.status == "success" for r in self.results):
            return "partial"
        return "failed"


class AnonymizationEngine:
    """
    Orchestrates anonymization of all data files in a source directory.

    Source files are never modified. Anonymized copies are written to:
      data/anonymized_raw_temp/<month_yyyymm>/anonymized_<original_filename>
    """

    def __init__(self, config: AnonymizationConfig, logger: logging.Logger) -> None:
        self._config = config
        self._logger = logger
        self._processors: list[BaseProcessor] = [
            InvoiceProcessor(config, logger),
            CostSetProcessor(config, logger),
        ]

    def run(self, source_dir: Path, month_yyyymm: str) -> AnonymizationSummary:
        output_dir = Path(self._config.output.base_dir) / month_yyyymm
        output_dir.mkdir(parents=True, exist_ok=True)

        summary = AnonymizationSummary(month=month_yyyymm, output_dir=output_dir)
        start = time.time()

        if not source_dir.exists():
            self._logger.error("Source directory not found: %s", source_dir)
            return summary

        files = sorted(f for f in source_dir.iterdir() if f.is_file() and not f.name.startswith("."))
        if not files:
            self._logger.warning("No files found in: %s", source_dir)
            return summary

        self._logger.info("=" * 60)
        self._logger.info("Anonymization run — month: %s", month_yyyymm)
        self._logger.info("Source : %s", source_dir)
        self._logger.info("Output : %s", output_dir)
        self._logger.info("Files  : %d", len(files))
        self._logger.info("=" * 60)

        for source_file in files:
            output_name = self._config.output.filename_prefix + source_file.name
            output_file = output_dir / output_name

            if output_file.exists() and not self._config.output.overwrite:
                self._logger.warning("Skipping (already exists, overwrite=False): %s", output_name)
                summary.results.append(ProcessResult(
                    status="skipped",
                    source_file=source_file,
                    output_file=output_file,
                    warnings=[f"Output already exists: {output_file}"],
                ))
                continue

            processor = self._find_processor(source_file)
            if processor is None:
                self._logger.warning("No processor for: %s (skipped)", source_file.name)
                summary.results.append(ProcessResult(
                    status="skipped",
                    source_file=source_file,
                    output_file=None,
                    warnings=[f"No processor registered for: {source_file.name}"],
                ))
                continue

            self._logger.info("Processing: %s", source_file.name)
            result = processor.process(source_file, output_file)
            summary.results.append(result)

        summary.total_duration = time.time() - start
        self._logger.info("-" * 60)
        self._logger.info(
            "Done: %d success  %d failed  %d skipped  (%.2fs)",
            len(summary.succeeded), len(summary.failed), len(summary.skipped),
            summary.total_duration,
        )
        return summary

    def _find_processor(self, file_path: Path) -> "BaseProcessor | None":
        for proc in self._processors:
            if proc.can_process(file_path):
                return proc
        return None
