"""
Tests for src/reports/generate_customer_con.py

Coverage:
  - _yyyymm_to_label  — month label formatting
  - _safe_float       — null/NaN handling
  - _build_col_spec   — column layout structure
  - _validate_pre_write — grand total tie-out checks
  - _write_sheet      — Excel sheet written correctly (headers, row count, formats)
  - generate_customer_con — end-to-end with an in-memory DuckDB fixture
  - missing historical months do not crash generation
  - customer names are not hard-coded
"""
from __future__ import annotations

import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.reports.generate_customer_con import (
    _build_col_spec,
    _safe_float,
    _validate_pre_write,
    _write_sheet,
    _yyyymm_to_label,
    generate_customer_con,
)


# ── unit tests ────────────────────────────────────────────────────────────────

class TestYyyymm:
    def test_known_month(self):
        assert _yyyymm_to_label(202604) == "Apr-26"

    def test_january(self):
        assert _yyyymm_to_label(202601) == "Jan-26"

    def test_december(self):
        assert _yyyymm_to_label(202512) == "Dec-25"

    def test_none_returns_empty_string(self):
        assert _yyyymm_to_label(None) == ""

    def test_string_input(self):
        assert _yyyymm_to_label("202604") == "Apr-26"


class TestSafeFloat:
    def test_numeric(self):
        assert _safe_float(1.5) == 1.5

    def test_none_returns_none(self):
        assert _safe_float(None) is None

    def test_string_returns_none(self):
        assert _safe_float("abc") is None

    def test_zero(self):
        assert _safe_float(0) == 0.0

    def test_nan_returns_none(self):
        import math
        assert _safe_float(float("nan")) is None


class TestBuildColSpec:
    def test_first_column_is_endcust(self):
        spec = _build_col_spec()
        assert spec[0][0] == "end_cust"
        assert spec[0][1] == "EndCust"

    def test_current_block_has_nine_columns(self):
        # Columns 1–9 are the current-month block (no separator)
        spec = _build_col_spec()
        current_block = [s for s in spec[:9] if s[0] is not None]
        assert len(current_block) == 9

    def test_four_historical_blocks_exist(self):
        spec = _build_col_spec()
        m1_cols = [s for s in spec if s[0] and s[0].startswith("m1_")]
        m4_cols = [s for s in spec if s[0] and s[0].startswith("m4_")]
        assert len(m1_cols) == 3
        assert len(m4_cols) == 3

    def test_separator_columns_have_no_mart_col(self):
        spec = _build_col_spec()
        separators = [s for s in spec if s[0] is None]
        assert len(separators) == 4  # one per historical block

    def test_no_hard_coded_customer_names(self):
        spec = _build_col_spec()
        for mart_col, label, fmt, width in spec:
            assert "CISCO" not in str(label)
            assert "GOOGLE" not in str(label)


class TestValidatePreWrite:
    def _make_rows(self, sp=1000.0, sm=600.0, dm=300.0):
        return [{"current_sp_ext_usd": sp,
                 "current_consol_sm_dollar": sm,
                 "current_dm_dollar": dm,
                 "end_cust": "ALPHA"}]

    def test_pass_when_totals_match(self):
        rows = self._make_rows()
        src  = {"sp_ext_usd": 1000.0, "consol_sm_dollar": 600.0, "dm_dollar": 300.0}
        checks = _validate_pre_write(rows, src)
        assert all(c["status"] in ("PASS", "INFO") for c in checks)

    def test_fail_when_sp_differs_beyond_tolerance(self):
        rows = self._make_rows(sp=1000.0)
        src  = {"sp_ext_usd": 1002.0, "consol_sm_dollar": 600.0, "dm_dollar": 300.0}
        checks = _validate_pre_write(rows, src)
        sp_check = next(c for c in checks if c["check"] == "grand_sp_ext_usd")
        assert sp_check["status"] == "FAIL"

    def test_blank_endcust_flagged(self):
        rows = [{"current_sp_ext_usd": 100.0, "current_consol_sm_dollar": 50.0,
                 "current_dm_dollar": 20.0, "end_cust": ""}]
        src = {"sp_ext_usd": 100.0, "consol_sm_dollar": 50.0, "dm_dollar": 20.0}
        checks = _validate_pre_write(rows, src)
        blank_check = next(c for c in checks if c["check"] == "blank_endcust_count")
        assert blank_check["status"] == "FAIL"

    def test_sm_pct_info_row_present(self):
        rows = self._make_rows()
        src  = {"sp_ext_usd": 1000.0, "consol_sm_dollar": 600.0, "dm_dollar": 300.0}
        checks = _validate_pre_write(rows, src)
        info_checks = [c for c in checks if c["status"] == "INFO"]
        assert len(info_checks) >= 1


class TestWriteSheet:
    """Write a minimal sheet and verify structure."""

    def _make_ws(self):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = "Customer CON"
        return wb, ws

    def test_headers_in_row_3(self):
        from openpyxl import Workbook
        wb, ws = self._make_ws()
        col_spec = _build_col_spec()
        rows = [{"end_cust": "ALPHA", "current_sp_ext_usd": 1000.0,
                 "current_consol_sm_dollar": 600.0, "current_dm_dollar": 300.0,
                 "current_consol_sm_pct": 0.6, "current_dm_pct": 0.3,
                 "mix": 0.01, "vol": 0.005, "total": 0.015,
                 "current_yyyymm": 202604, "m1_yyyymm": 202603,
                 "m1_sp_ext_usd": None, "m1_consol_sm_pct": None, "m1_dm_pct": None,
                 "m2_yyyymm": 202602, "m2_sp_ext_usd": None,
                 "m2_consol_sm_pct": None, "m2_dm_pct": None,
                 "m3_yyyymm": 202601, "m3_sp_ext_usd": None,
                 "m3_consol_sm_pct": None, "m3_dm_pct": None,
                 "m4_yyyymm": 202512, "m4_sp_ext_usd": None,
                 "m4_consol_sm_pct": None, "m4_dm_pct": None,
                 "item_group": "CON"}]
        yyyymm_values = {"current": 202604, "m1": 202603,
                         "m2": 202602, "m3": 202601, "m4": 202512}
        _write_sheet(ws, rows, col_spec, yyyymm_values)

        # Row 3 col 1 should be "EndCust"
        assert ws.cell(row=3, column=1).value == "EndCust"
        # Row 3 col 2 should be "SP Ext US$"
        assert ws.cell(row=3, column=2).value == "SP Ext US$"

    def test_data_starts_at_row_4(self):
        from openpyxl import Workbook
        wb, ws = self._make_ws()
        col_spec = _build_col_spec()
        rows = [{"end_cust": "ALPHA", "current_sp_ext_usd": 1000.0,
                 "current_consol_sm_dollar": 600.0, "current_dm_dollar": 300.0,
                 "current_consol_sm_pct": 0.6, "current_dm_pct": 0.3,
                 "mix": 0.01, "vol": 0.005, "total": 0.015,
                 "current_yyyymm": 202604, "m1_yyyymm": 202603,
                 "m1_sp_ext_usd": None, "m1_consol_sm_pct": None, "m1_dm_pct": None,
                 "m2_yyyymm": None, "m2_sp_ext_usd": None,
                 "m2_consol_sm_pct": None, "m2_dm_pct": None,
                 "m3_yyyymm": None, "m3_sp_ext_usd": None,
                 "m3_consol_sm_pct": None, "m3_dm_pct": None,
                 "m4_yyyymm": None, "m4_sp_ext_usd": None,
                 "m4_consol_sm_pct": None, "m4_dm_pct": None,
                 "item_group": "CON"}]
        yyyymm_values = {"current": 202604, "m1": 202603}
        _write_sheet(ws, rows, col_spec, yyyymm_values)

        assert ws.cell(row=4, column=1).value == "ALPHA"
        # Grand total row = row 5 when 1 data row
        assert ws.cell(row=5, column=1).value == "Grand Total"

    def test_row_count_matches_input(self):
        from openpyxl import Workbook
        wb, ws = self._make_ws()
        col_spec = _build_col_spec()
        n_rows = 5
        rows = [
            {"end_cust": f"CUST{i}", "current_sp_ext_usd": float(i * 100),
             "current_consol_sm_dollar": float(i * 60), "current_dm_dollar": float(i * 30),
             "current_consol_sm_pct": 0.6, "current_dm_pct": 0.3,
             "mix": 0.0, "vol": 0.0, "total": 0.0,
             "current_yyyymm": 202604, "m1_yyyymm": 202603,
             "m1_sp_ext_usd": None, "m1_consol_sm_pct": None, "m1_dm_pct": None,
             "m2_yyyymm": None, "m2_sp_ext_usd": None,
             "m2_consol_sm_pct": None, "m2_dm_pct": None,
             "m3_yyyymm": None, "m3_sp_ext_usd": None,
             "m3_consol_sm_pct": None, "m3_dm_pct": None,
             "m4_yyyymm": None, "m4_sp_ext_usd": None,
             "m4_consol_sm_pct": None, "m4_dm_pct": None,
             "item_group": "CON"}
            for i in range(1, n_rows + 1)
        ]
        yyyymm_values = {"current": 202604, "m1": 202603}
        _write_sheet(ws, rows, col_spec, yyyymm_values)

        # Rows 4 through 4+n_rows-1 should be data; row 4+n_rows is total
        for i in range(n_rows):
            assert ws.cell(row=4 + i, column=1).value == f"CUST{i + 1}"

    def test_number_formats_applied(self):
        from openpyxl import Workbook
        wb, ws = self._make_ws()
        col_spec = _build_col_spec()
        rows = [{"end_cust": "ALPHA", "current_sp_ext_usd": 1000.0,
                 "current_consol_sm_dollar": 600.0, "current_dm_dollar": 300.0,
                 "current_consol_sm_pct": 0.6, "current_dm_pct": 0.3,
                 "mix": 0.01, "vol": 0.005, "total": 0.015,
                 "current_yyyymm": 202604, "m1_yyyymm": None,
                 "m1_sp_ext_usd": None, "m1_consol_sm_pct": None, "m1_dm_pct": None,
                 "m2_yyyymm": None, "m2_sp_ext_usd": None,
                 "m2_consol_sm_pct": None, "m2_dm_pct": None,
                 "m3_yyyymm": None, "m3_sp_ext_usd": None,
                 "m3_consol_sm_pct": None, "m3_dm_pct": None,
                 "m4_yyyymm": None, "m4_sp_ext_usd": None,
                 "m4_consol_sm_pct": None, "m4_dm_pct": None,
                 "item_group": "CON"}]
        yyyymm_values = {"current": 202604}
        _write_sheet(ws, rows, col_spec, yyyymm_values)

        sp_cell  = ws.cell(row=4, column=2)   # SP Ext US$
        pct_cell = ws.cell(row=4, column=5)   # SM%
        assert "#,##0" in sp_cell.number_format
        assert "%" in pct_cell.number_format

    def test_missing_historical_months_do_not_crash(self):
        """All historical columns None should produce a valid sheet."""
        from openpyxl import Workbook
        wb, ws = self._make_ws()
        col_spec = _build_col_spec()
        rows = [{"end_cust": "NEWCO", "current_sp_ext_usd": 500.0,
                 "current_consol_sm_dollar": 250.0, "current_dm_dollar": 100.0,
                 "current_consol_sm_pct": 0.5, "current_dm_pct": 0.2,
                 "mix": 0.0, "vol": 0.0, "total": 0.0,
                 "current_yyyymm": 202604,
                 "m1_yyyymm": None, "m1_sp_ext_usd": None,
                 "m1_consol_sm_pct": None, "m1_dm_pct": None,
                 "m2_yyyymm": None, "m2_sp_ext_usd": None,
                 "m2_consol_sm_pct": None, "m2_dm_pct": None,
                 "m3_yyyymm": None, "m3_sp_ext_usd": None,
                 "m3_consol_sm_pct": None, "m3_dm_pct": None,
                 "m4_yyyymm": None, "m4_sp_ext_usd": None,
                 "m4_consol_sm_pct": None, "m4_dm_pct": None,
                 "item_group": "CON"}]
        yyyymm_values = {"current": 202604}
        # Should not raise
        _write_sheet(ws, rows, col_spec, yyyymm_values)
        assert ws.cell(row=4, column=1).value == "NEWCO"


# ── integration test (in-memory DuckDB) ──────────────────────────────────────

@pytest.fixture
def duckdb_con(tmp_path):
    """
    Create an in-memory DuckDB with mart_sqldb and mart_customer_con_wide
    populated with a small fixture (two customers, current + one prior month).
    """
    import duckdb

    con = duckdb.connect()
    con.execute("CREATE SCHEMA reporting_automation")

    # mart_sqldb fixture
    con.execute("""
    CREATE TABLE reporting_automation.mart_sqldb AS
    SELECT * FROM (VALUES
      (202604, 'ALPHA', 'CON', 1000.0, 600.0, 300.0),
      (202604, 'BETA',  'CON',  500.0, 200.0, 100.0),
      (202603, 'ALPHA', 'CON',  800.0, 440.0, 220.0),
      (202603, 'BETA',  'CON',  600.0, 240.0, 120.0)
    ) t(inv_yyyymm, end_cust, item_group, ext_inv_val, consol_sm_usd, dm_usd)
    """)

    # mart_customer_con_wide fixture (mirrors what the SQL mart produces)
    con.execute("""
    CREATE TABLE reporting_automation.mart_customer_con_wide AS
    SELECT * FROM (VALUES
      ('ALPHA', 'CON', 202604,
       1000.0,  600.0,  300.0,  0.6,  0.3,
       0.02, 0.005, 0.025,
       202603, 800.0, 0.55, 0.275,
       202602, NULL, NULL, NULL,
       202601, NULL, NULL, NULL,
       202512, NULL, NULL, NULL),
      ('BETA', 'CON', 202604,
        500.0,  200.0,  100.0,  0.4,  0.2,
        0.0, 0.003, 0.003,
        202603, 600.0, 0.4, 0.2,
        202602, NULL, NULL, NULL,
        202601, NULL, NULL, NULL,
        202512, NULL, NULL, NULL)
    ) t(
      end_cust, item_group, current_yyyymm,
      current_sp_ext_usd, current_consol_sm_dollar, current_dm_dollar,
      current_consol_sm_pct, current_dm_pct,
      mix, vol, total,
      m1_yyyymm, m1_sp_ext_usd, m1_consol_sm_pct, m1_dm_pct,
      m2_yyyymm, m2_sp_ext_usd, m2_consol_sm_pct, m2_dm_pct,
      m3_yyyymm, m3_sp_ext_usd, m3_consol_sm_pct, m3_dm_pct,
      m4_yyyymm, m4_sp_ext_usd, m4_consol_sm_pct, m4_dm_pct
    )
    """)

    yield con
    con.close()


@pytest.fixture
def minimal_config(tmp_path):
    out_dir = tmp_path / "output" / "2026" / "04" / "v1"
    out_dir.mkdir(parents=True)
    return {
        "month": "2026-04",
        "run_version": 1,
        "paths": {"output_version_dir": str(out_dir)},
    }


class TestGenerateCustomerCon:
    def test_workbook_created(self, duckdb_con, minimal_config, tmp_path):
        wb_path = generate_customer_con("2026-04", minimal_config, con=duckdb_con)
        assert Path(wb_path).exists(), f"Expected workbook at {wb_path}"

    def test_sheet_named_customer_con(self, duckdb_con, minimal_config):
        import openpyxl
        wb_path = generate_customer_con("2026-04", minimal_config, con=duckdb_con)
        wb = openpyxl.load_workbook(wb_path)
        assert "Customer CON" in wb.sheetnames

    def test_expected_headers_present(self, duckdb_con, minimal_config):
        import openpyxl
        wb_path = generate_customer_con("2026-04", minimal_config, con=duckdb_con)
        wb = openpyxl.load_workbook(wb_path)
        ws = wb["Customer CON"]
        headers = [ws.cell(row=3, column=c).value for c in range(1, 10)]
        assert "EndCust"   in headers
        assert "SP Ext US$" in headers
        assert "Consol SM$" in headers
        assert "DM$"        in headers
        assert "SM%"        in headers
        assert "DM%"        in headers
        assert "Mix"        in headers
        assert "Vol"        in headers
        assert "Total"      in headers

    def test_row_count_matches_mart(self, duckdb_con, minimal_config):
        import openpyxl
        wb_path = generate_customer_con("2026-04", minimal_config, con=duckdb_con)
        wb = openpyxl.load_workbook(wb_path, data_only=True)
        ws = wb["Customer CON"]
        # Rows 4 and 5 should be ALPHA and BETA; row 6 = Grand Total
        data_rows = [
            ws.cell(row=r, column=1).value
            for r in range(4, ws.max_row + 1)
            if ws.cell(row=r, column=1).value not in (None, "", "Grand Total")
        ]
        assert len(data_rows) == 2

    def test_sp_ext_usd_written_as_numeric(self, duckdb_con, minimal_config):
        import openpyxl
        wb_path = generate_customer_con("2026-04", minimal_config, con=duckdb_con)
        wb = openpyxl.load_workbook(wb_path, data_only=True)
        ws = wb["Customer CON"]
        # Col 2, row 4 = first customer's SP Ext US$
        val = ws.cell(row=4, column=2).value
        assert isinstance(val, (int, float)), f"Expected numeric, got {type(val)}: {val!r}"

    def test_currency_format_applied(self, duckdb_con, minimal_config):
        import openpyxl
        wb_path = generate_customer_con("2026-04", minimal_config, con=duckdb_con)
        wb = openpyxl.load_workbook(wb_path)
        ws = wb["Customer CON"]
        sp_cell = ws.cell(row=4, column=2)
        assert "#,##0" in (sp_cell.number_format or ""), \
            f"Expected currency format, got: {sp_cell.number_format}"

    def test_percentage_format_applied(self, duckdb_con, minimal_config):
        import openpyxl
        wb_path = generate_customer_con("2026-04", minimal_config, con=duckdb_con)
        wb = openpyxl.load_workbook(wb_path)
        ws = wb["Customer CON"]
        # Col 5 = SM%
        pct_cell = ws.cell(row=4, column=5)
        assert "%" in (pct_cell.number_format or ""), \
            f"Expected percentage format, got: {pct_cell.number_format}"

    def test_grand_total_row_present(self, duckdb_con, minimal_config):
        import openpyxl
        wb_path = generate_customer_con("2026-04", minimal_config, con=duckdb_con)
        wb = openpyxl.load_workbook(wb_path, data_only=True)
        ws = wb["Customer CON"]
        last_row_val = ws.cell(row=ws.max_row, column=1).value
        assert last_row_val == "Grand Total"

    def test_dollar_totals_match_input(self, duckdb_con, minimal_config):
        import openpyxl
        wb_path = generate_customer_con("2026-04", minimal_config, con=duckdb_con)
        wb = openpyxl.load_workbook(wb_path, data_only=True)
        ws = wb["Customer CON"]
        # Sum col 2 (SP Ext US$) for data rows only (rows 4 and 5)
        total_sp = sum(
            ws.cell(row=r, column=2).value or 0
            for r in range(4, ws.max_row)  # excludes total row
        )
        assert abs(total_sp - 1500.0) < 0.01, f"Expected 1500, got {total_sp}"

    def test_pre_write_validation_csv_created(self, duckdb_con, minimal_config, tmp_path):
        generate_customer_con("2026-04", minimal_config, con=duckdb_con)
        csv_path = Path("data/validation/2026/04/customer_con_pre_write_validation.csv")
        assert csv_path.exists(), f"Expected CSV at {csv_path}"

    def test_post_write_validation_csv_created(self, duckdb_con, minimal_config):
        generate_customer_con("2026-04", minimal_config, con=duckdb_con)
        csv_path = Path("data/validation/2026/04/customer_con_excel_write_validation.csv")
        assert csv_path.exists(), f"Expected CSV at {csv_path}"

    def test_customer_names_not_hard_coded_in_output(self, duckdb_con, minimal_config):
        """Output workbook should contain ALPHA and BETA (from fixture) — not fixed names."""
        import openpyxl
        wb_path = generate_customer_con("2026-04", minimal_config, con=duckdb_con)
        wb = openpyxl.load_workbook(wb_path, data_only=True)
        ws = wb["Customer CON"]
        names = {
            ws.cell(row=r, column=1).value
            for r in range(4, ws.max_row)
        }
        assert "ALPHA" in names
        assert "BETA"  in names
