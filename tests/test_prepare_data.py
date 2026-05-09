"""
Tests for src/prepare_data.py — source metadata stamping on revenue frames.

Coverage:
  - _infer_source_domain()  — domain tag detection from key / filename
  - _enabled_raw_sources()  — returns _RawSourceInfo with correct metadata
  - _prepare_many()         — revenue.parquet has source_key, source_file,
                               source_domain, domain; row count is preserved
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.prepare_data import (
    PrepareResult,
    _RawSourceInfo,
    _enabled_raw_sources,
    _infer_source_domain,
    _prepare_many,
)


# ---------------------------------------------------------------------------
# _infer_source_domain
# ---------------------------------------------------------------------------

class TestInferSourceDomain:
    def test_hsiocan_from_source_key(self):
        assert _infer_source_domain("revenue_hsiocan", "file.xlsx") == "HSIOCAN"

    def test_hsiousa_from_source_key(self):
        assert _infer_source_domain("revenue_hsiousa", "file.xlsx") == "HSIOUSA"

    def test_hsiochn_from_dest_filename(self):
        assert _infer_source_domain("revenue", "HSIOCHN_REVENUE.xlsx") == "HSIOCHN"

    def test_hsiocfc_from_dest_filename(self):
        assert _infer_source_domain("revenue", "HSIOCFC_REVENUE.xlsx") == "HSIOCFC"

    def test_no_match_returns_empty_string(self):
        assert _infer_source_domain("revenue_generic", "data.xlsx") == ""

    def test_case_insensitive_key(self):
        assert _infer_source_domain("Revenue_HSIOCAN", "file.xlsx") == "HSIOCAN"

    def test_case_insensitive_filename(self):
        assert _infer_source_domain("revenue", "hsiousa_revenue.xlsx") == "HSIOUSA"

    def test_key_match_found_before_filename(self):
        # source_key contains HSIOCAN; filename contains HSIOUSA
        # iteration order: HSIOCAN, HSIOUSA, HSIOCHN, HSIOCFC — HSIOCAN wins
        result = _infer_source_domain("revenue_hsiocan", "HSIOUSA_REVENUE.xlsx")
        assert result == "HSIOCAN"


# ---------------------------------------------------------------------------
# _enabled_raw_sources
# ---------------------------------------------------------------------------

class TestEnabledRawSources:
    def _config(self, sources: dict) -> dict:
        return {"download_sources": sources}

    def test_disabled_source_excluded(self, tmp_path):
        cfg = self._config({
            "revenue_hsiousa": {
                "enabled": False,
                "dest_filename": "HSIOUSA_REVENUE.xlsx",
                "options": {"report_type": "revenue"},
            },
        })
        result = _enabled_raw_sources(cfg, tmp_path)
        assert result["revenue"] == []

    def test_source_without_dest_filename_excluded(self, tmp_path):
        cfg = self._config({
            "revenue_hsiocan": {
                "enabled": True,
                "options": {"report_type": "revenue"},
            },
        })
        result = _enabled_raw_sources(cfg, tmp_path)
        assert result["revenue"] == []

    def test_revenue_source_info_fields(self, tmp_path):
        cfg = self._config({
            "revenue_hsiousa": {
                "enabled": True,
                "dest_filename": "HSIOUSA_REVENUE.xlsx",
                "options": {"report_type": "revenue"},
            },
        })
        result = _enabled_raw_sources(cfg, tmp_path)
        assert len(result["revenue"]) == 1
        src = result["revenue"][0]
        assert src.source_key == "revenue_hsiousa"
        assert src.source_file == "HSIOUSA_REVENUE.xlsx"
        assert src.source_domain == "HSIOUSA"
        assert src.path == tmp_path / "HSIOUSA_REVENUE.xlsx"

    def test_backlog_source_classified_correctly(self, tmp_path):
        cfg = self._config({
            "backlog_hsiocan": {
                "enabled": True,
                "dest_filename": "HSIOCAN_BACKLOG.xlsx",
                "options": {"report_type": "backlog"},
            },
        })
        result = _enabled_raw_sources(cfg, tmp_path)
        assert len(result["backlog"]) == 1
        assert result["revenue"] == []

    def test_multiple_revenue_sources(self, tmp_path):
        cfg = self._config({
            "revenue_hsiousa": {
                "enabled": True,
                "dest_filename": "HSIOUSA_REVENUE.xlsx",
                "options": {"report_type": "revenue"},
            },
            "revenue_hsiocan": {
                "enabled": True,
                "dest_filename": "HSIOCAN_REVENUE.xlsx",
                "options": {"report_type": "revenue"},
            },
        })
        result = _enabled_raw_sources(cfg, tmp_path)
        assert len(result["revenue"]) == 2
        keys = {s.source_key for s in result["revenue"]}
        assert keys == {"revenue_hsiousa", "revenue_hsiocan"}


# ---------------------------------------------------------------------------
# _prepare_many — source metadata stamping
# ---------------------------------------------------------------------------

def _write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


_REVENUE_ROW = {
    "inv_date": "2026-04-01",
    "bill_to": "C001",
    "item_number": "I001",
    "site": "USA",
    "sales_order": "SO001",
    "ext_inv_val_usd": "100.0",
    "qty_invoiced": "5",
    "currency_original": "USD",
}


@pytest.fixture()
def pl():
    pytest.importorskip("polars")
    import polars as _pl
    return _pl


class TestPrepareManySourceMetadata:
    def test_source_columns_present_in_output(self, tmp_path, pl):
        src_file = tmp_path / "HSIOUSA_REVENUE.csv"
        _write_csv(src_file, [_REVENUE_ROW])

        sources = [
            _RawSourceInfo(
                path=src_file,
                source_key="revenue_hsiousa",
                source_file="HSIOUSA_REVENUE.csv",
                source_domain="HSIOUSA",
            )
        ]
        out_path = tmp_path / "revenue.parquet"
        result = PrepareResult(prepared_dir=str(tmp_path))

        _prepare_many(pl, "revenue", sources, out_path, "Sheet1", result, required=True, stamp_source_metadata=True)

        df = pl.read_parquet(str(out_path))
        assert "source_key" in df.columns
        assert "source_file" in df.columns
        assert "source_domain" in df.columns
        assert "domain" in df.columns

    def test_source_column_values_correct(self, tmp_path, pl):
        src_file = tmp_path / "HSIOUSA_REVENUE.csv"
        _write_csv(src_file, [_REVENUE_ROW])

        sources = [
            _RawSourceInfo(
                path=src_file,
                source_key="revenue_hsiousa",
                source_file="HSIOUSA_REVENUE.csv",
                source_domain="HSIOUSA",
            )
        ]
        out_path = tmp_path / "revenue.parquet"
        result = PrepareResult(prepared_dir=str(tmp_path))

        _prepare_many(pl, "revenue", sources, out_path, "Sheet1", result, required=True, stamp_source_metadata=True)

        df = pl.read_parquet(str(out_path))
        row = df.row(0, named=True)
        assert row["source_key"] == "revenue_hsiousa"
        assert row["source_file"] == "HSIOUSA_REVENUE.csv"
        assert row["source_domain"] == "HSIOUSA"

    def test_domain_filled_from_source_domain_when_absent(self, tmp_path, pl):
        src_file = tmp_path / "HSIOUSA_REVENUE.csv"
        _write_csv(src_file, [_REVENUE_ROW])  # no domain column

        sources = [
            _RawSourceInfo(
                path=src_file,
                source_key="revenue_hsiousa",
                source_file="HSIOUSA_REVENUE.csv",
                source_domain="HSIOUSA",
            )
        ]
        out_path = tmp_path / "revenue.parquet"
        result = PrepareResult(prepared_dir=str(tmp_path))

        _prepare_many(pl, "revenue", sources, out_path, "Sheet1", result, required=True, stamp_source_metadata=True)

        df = pl.read_parquet(str(out_path))
        assert df["domain"][0] == "HSIOUSA"

    def test_domain_preserved_when_already_set(self, tmp_path, pl):
        row_with_domain = {**_REVENUE_ROW, "domain": "HSIOCAN"}
        src_file = tmp_path / "HSIOCAN_REVENUE.csv"
        _write_csv(src_file, [row_with_domain])

        sources = [
            _RawSourceInfo(
                path=src_file,
                source_key="revenue_hsiocan",
                source_file="HSIOCAN_REVENUE.csv",
                source_domain="HSIOCAN",
            )
        ]
        out_path = tmp_path / "revenue.parquet"
        result = PrepareResult(prepared_dir=str(tmp_path))

        _prepare_many(pl, "revenue", sources, out_path, "Sheet1", result, required=True, stamp_source_metadata=True)

        df = pl.read_parquet(str(out_path))
        assert df["domain"][0] == "HSIOCAN"

    def test_row_count_equals_sum_of_all_input_rows(self, tmp_path, pl):
        rows_usa = [_REVENUE_ROW, {**_REVENUE_ROW, "bill_to": "C002"}]
        rows_can = [
            {**_REVENUE_ROW, "bill_to": "C003", "domain": "HSIOCAN"},
            {**_REVENUE_ROW, "bill_to": "C004", "domain": "HSIOCAN"},
            {**_REVENUE_ROW, "bill_to": "C005", "domain": "HSIOCAN"},
        ]

        usa_file = tmp_path / "HSIOUSA_REVENUE.csv"
        can_file = tmp_path / "HSIOCAN_REVENUE.csv"
        _write_csv(usa_file, rows_usa)
        _write_csv(can_file, rows_can)

        sources = [
            _RawSourceInfo(path=usa_file, source_key="revenue_hsiousa",
                           source_file="HSIOUSA_REVENUE.csv", source_domain="HSIOUSA"),
            _RawSourceInfo(path=can_file, source_key="revenue_hsiocan",
                           source_file="HSIOCAN_REVENUE.csv", source_domain="HSIOCAN"),
        ]
        out_path = tmp_path / "revenue.parquet"
        result = PrepareResult(prepared_dir=str(tmp_path))

        _prepare_many(pl, "revenue", sources, out_path, "Sheet1", result, required=True, stamp_source_metadata=True)

        df = pl.read_parquet(str(out_path))
        assert len(df) == len(rows_usa) + len(rows_can)

    def test_each_row_carries_its_own_source_key(self, tmp_path, pl):
        usa_file = tmp_path / "HSIOUSA_REVENUE.csv"
        can_file = tmp_path / "HSIOCAN_REVENUE.csv"
        _write_csv(usa_file, [_REVENUE_ROW])
        _write_csv(can_file, [{**_REVENUE_ROW, "bill_to": "C999"}])

        sources = [
            _RawSourceInfo(path=usa_file, source_key="revenue_hsiousa",
                           source_file="HSIOUSA_REVENUE.csv", source_domain="HSIOUSA"),
            _RawSourceInfo(path=can_file, source_key="revenue_hsiocan",
                           source_file="HSIOCAN_REVENUE.csv", source_domain="HSIOCAN"),
        ]
        out_path = tmp_path / "revenue.parquet"
        result = PrepareResult(prepared_dir=str(tmp_path))

        _prepare_many(pl, "revenue", sources, out_path, "Sheet1", result, required=True, stamp_source_metadata=True)

        df = pl.read_parquet(str(out_path))
        source_keys = set(df["source_key"].to_list())
        assert source_keys == {"revenue_hsiousa", "revenue_hsiocan"}

    def test_no_metadata_stamped_when_flag_false(self, tmp_path, pl):
        src_file = tmp_path / "backlog.csv"
        _write_csv(src_file, [{"order_number": "B001", "order_value": "500"}])

        sources = [
            _RawSourceInfo(path=src_file, source_key="backlog_hsiousa",
                           source_file="backlog.csv", source_domain="HSIOUSA"),
        ]
        out_path = tmp_path / "backlog.parquet"
        result = PrepareResult(prepared_dir=str(tmp_path))

        _prepare_many(pl, "backlog", sources, out_path, "Sheet1", result, required=True, stamp_source_metadata=False)

        df = pl.read_parquet(str(out_path))
        assert "source_key" not in df.columns
        assert "source_domain" not in df.columns
