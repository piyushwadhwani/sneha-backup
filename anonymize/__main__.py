"""Standalone CLI entry point: python -m anonymize --source <dir> --month <YYYYMM>"""
from __future__ import annotations

import sys
from pathlib import Path

import click

# Allow running from repo root without installing the package
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from anonymize.config import AnonymizationConfig
from anonymize.engine import AnonymizationEngine
from anonymize.utils.logger import setup_anonymize_logger


@click.command()
@click.option("--source", required=True, help="Path to source directory containing files to anonymize.")
@click.option("--month", required=True, help="Output month in YYYYMM format (e.g. 202501).")
@click.option("--overwrite", is_flag=True, default=False, help="Overwrite existing output files.")
@click.option(
    "--config-file",
    default="config/anonymization.yaml",
    show_default=True,
    help="Path to anonymization config YAML.",
)
def main(source: str, month: str, overwrite: bool, config_file: str) -> None:
    """Anonymize data files for non-production use (testing, demos, development)."""
    if len(month) != 6 or not month.isdigit():
        click.echo(f"Error: --month must be YYYYMM format (e.g. 202501), got: {month}", err=True)
        sys.exit(1)

    config_path = Path(config_file)
    config = AnonymizationConfig.from_yaml(config_path) if config_path.is_file() else AnonymizationConfig.default()
    config.output.overwrite = overwrite

    logger = setup_anonymize_logger(config.log_dir, month)
    engine = AnonymizationEngine(config, logger)
    summary = engine.run(Path(source), month)

    click.echo(f"\nStatus : {summary.overall_status}")
    click.echo(f"Output : {summary.output_dir}")
    click.echo(f"Files  : {len(summary.succeeded)} success  {len(summary.failed)} failed  {len(summary.skipped)} skipped")

    if summary.failed:
        for r in summary.failed:
            for err in r.errors:
                click.echo(f"  ERROR: {r.source_file.name}: {err}", err=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
