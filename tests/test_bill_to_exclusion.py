"""
Tests for the Bill To exclusion logic implemented in:
  - src/sqlmesh_project/models/staging/stg_revenue.sql  (WHERE NOT EXISTS filter)
  - src/sqlmesh_project/models/staging/map_bill_to_exclude.sql (normalised exclude list)

Strategy: replicate the exact SQL logic in an in-memory DuckDB connection.
This keeps tests fast (no SQLMesh plan needed) while verifying the real
WHERE NOT EXISTS expression that runs in production.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

duckdb = pytest.importorskip("duckdb")


# ---------------------------------------------------------------------------
# Helpers — mirror the SQL used in stg_revenue.sql / map_bill_to_exclude.sql
# ---------------------------------------------------------------------------

_EXCLUSION_WHERE = """
WHERE NOT EXISTS (
  SELECT 1
  FROM map_bill_to_exclude excl
  WHERE excl.bill_to_exclude = UPPER(TRIM(CAST(r.bill_to AS VARCHAR)))
    AND (
      excl.domain = ''
      OR excl.domain = UPPER(TRIM(CAST(r.domain AS VARCHAR)))
    )
)
"""

_MAP_INSERT_SQL = """
-- Mirrors map_bill_to_exclude.sql normalisation
INSERT INTO map_bill_to_exclude
SELECT DISTINCT
  COALESCE(UPPER(TRIM(CAST(domain         AS VARCHAR))), '') AS domain,
  UPPER(TRIM(CAST(bill_to_exclude         AS VARCHAR)))      AS bill_to_exclude
FROM raw_exclude
WHERE NULLIF(TRIM(CAST(bill_to_exclude AS VARCHAR)), '') IS NOT NULL
"""


def _make_db(
    revenue_rows: list[tuple],
    exclude_rows: list[tuple],
) -> "duckdb.DuckDBPyConnection":
    """
    Build an in-memory DuckDB connection with:
      stg_revenue_raw      — the raw revenue rows (bill_to, domain, ...)
      raw_exclude          — raw exclude values before normalisation
      map_bill_to_exclude  — normalised exclude list (mirrors map_bill_to_exclude.sql)
    """
    con = duckdb.connect(":memory:")

    con.execute("""
        CREATE TABLE stg_revenue_raw (
          bill_to       VARCHAR,
          domain        VARCHAR,
          inv_yyyymm    VARCHAR,
          sales_order   VARCHAR,
          invoice_number VARCHAR,
          customer_name VARCHAR,
          ext_inv_val_usd VARCHAR
        )
    """)
    for row in revenue_rows:
        con.execute("INSERT INTO stg_revenue_raw VALUES (?, ?, ?, ?, ?, ?, ?)", list(row))

    con.execute("""
        CREATE TABLE raw_exclude (
          domain          VARCHAR,
          bill_to_exclude VARCHAR
        )
    """)
    for row in exclude_rows:
        con.execute("INSERT INTO raw_exclude VALUES (?, ?)", list(row))

    con.execute("CREATE TABLE map_bill_to_exclude (domain VARCHAR, bill_to_exclude VARCHAR)")
    con.execute(_MAP_INSERT_SQL)

    return con


def _count_after_exclusion(con, extra_where: str = "") -> int:
    sql = f"SELECT COUNT(*) FROM stg_revenue_raw r {_EXCLUSION_WHERE} {extra_where}"
    return con.execute(sql).fetchone()[0]


# ---------------------------------------------------------------------------
# Revenue row factory
# ---------------------------------------------------------------------------

def _row(bill_to, domain="HSIOCHN", **kwargs) -> tuple:
    defaults = ("202601", "SO001", "INV001", "Customer A", "1000.0")
    return (
        bill_to,
        domain,
        kwargs.get("inv_yyyymm", defaults[0]),
        kwargs.get("sales_order", defaults[1]),
        kwargs.get("invoice_number", defaults[2]),
        kwargs.get("customer_name", defaults[3]),
        kwargs.get("ext_inv_val_usd", defaults[4]),
    )


# ---------------------------------------------------------------------------
# Core exclusion behaviour
# ---------------------------------------------------------------------------

class TestExclusionCoreLogic:
    def test_matching_row_is_removed(self):
        con = _make_db(
            revenue_rows=[_row("AHS1", "HSIOCHN")],
            exclude_rows=[("HSIOCHN", "AHS1")],
        )
        assert _count_after_exclusion(con) == 0

    def test_non_matching_bill_to_remains(self):
        con = _make_db(
            revenue_rows=[_row("GOOD1", "HSIOCHN")],
            exclude_rows=[("HSIOCHN", "AHS1")],
        )
        assert _count_after_exclusion(con) == 1

    def test_multiple_rows_only_matching_removed(self):
        con = _make_db(
            revenue_rows=[
                _row("AHS1", "HSIOCHN"),   # excluded
                _row("GOOD1", "HSIOCHN"),  # kept
                _row("GOOD2", "HSIOCHN"),  # kept
            ],
            exclude_rows=[("HSIOCHN", "AHS1")],
        )
        assert _count_after_exclusion(con) == 2

    def test_empty_exclude_list_keeps_all_rows(self):
        con = _make_db(
            revenue_rows=[_row("AHS1"), _row("ACC01USD"), _row("FOC1")],
            exclude_rows=[],
        )
        assert _count_after_exclusion(con) == 3


# ---------------------------------------------------------------------------
# Normalisation — whitespace and case
# ---------------------------------------------------------------------------

class TestNormalisation:
    def test_leading_trailing_whitespace_in_bill_to_still_excluded(self):
        con = _make_db(
            revenue_rows=[_row("  AHS1  ", "HSIOCHN")],
            exclude_rows=[("HSIOCHN", "AHS1")],
        )
        assert _count_after_exclusion(con) == 0

    def test_lowercase_bill_to_still_excluded(self):
        con = _make_db(
            revenue_rows=[_row("ahs1", "hsiochn")],
            exclude_rows=[("HSIOCHN", "AHS1")],
        )
        assert _count_after_exclusion(con) == 0

    def test_mixed_case_bill_to_still_excluded(self):
        con = _make_db(
            revenue_rows=[_row("Ahs1", "HSIOCHN")],
            exclude_rows=[("HSIOCHN", "AHS1")],
        )
        assert _count_after_exclusion(con) == 0

    def test_whitespace_in_exclude_entry_normalised(self):
        # Exclude entry has padding — map_bill_to_exclude normalises it
        con = _make_db(
            revenue_rows=[_row("AHS1", "HSIOCHN")],
            exclude_rows=[("HSIOCHN", "  AHS1  ")],
        )
        assert _count_after_exclusion(con) == 0

    def test_lowercase_exclude_entry_normalised(self):
        con = _make_db(
            revenue_rows=[_row("AHS1", "HSIOCHN")],
            exclude_rows=[("hsiochn", "ahs1")],
        )
        assert _count_after_exclusion(con) == 0


# ---------------------------------------------------------------------------
# Null / blank Bill To
# ---------------------------------------------------------------------------

class TestNullBillTo:
    def test_null_bill_to_is_not_excluded(self):
        con = _make_db(
            revenue_rows=[_row(None, "HSIOCHN")],
            exclude_rows=[("HSIOCHN", "AHS1")],
        )
        # NULL bill_to cannot match any exclude entry (NULL != anything)
        assert _count_after_exclusion(con) == 1

    def test_blank_bill_to_is_not_excluded(self):
        con = _make_db(
            revenue_rows=[_row("", "HSIOCHN")],
            exclude_rows=[("HSIOCHN", "AHS1")],
        )
        # '' normalises to '' via UPPER(TRIM('')); 'AHS1' != '' so not excluded
        assert _count_after_exclusion(con) == 1

    def test_whitespace_only_bill_to_is_not_excluded(self):
        con = _make_db(
            revenue_rows=[_row("   ", "HSIOCHN")],
            exclude_rows=[("HSIOCHN", "AHS1")],
        )
        assert _count_after_exclusion(con) == 1

    def test_blank_exclude_entry_is_ignored(self):
        # Blank bill_to_exclude values are filtered out by map_bill_to_exclude
        con = _make_db(
            revenue_rows=[_row("AHS1", "HSIOCHN"), _row("ANYTHING", "HSIOCHN")],
            exclude_rows=[("HSIOCHN", ""), ("HSIOCHN", None)],
        )
        # No valid exclude entries → both rows kept
        assert _count_after_exclusion(con) == 2


# ---------------------------------------------------------------------------
# Domain scoping
# ---------------------------------------------------------------------------

class TestDomainScoping:
    def test_domain_match_excludes_row(self):
        con = _make_db(
            revenue_rows=[_row("AHS1", "HSIOCHN")],
            exclude_rows=[("HSIOCHN", "AHS1")],
        )
        assert _count_after_exclusion(con) == 0

    def test_domain_mismatch_row_is_kept(self):
        # AHS1 excluded only for HSIOCHN; HSIOUSA row is kept
        con = _make_db(
            revenue_rows=[_row("AHS1", "HSIOUSA")],
            exclude_rows=[("HSIOCHN", "AHS1")],
        )
        assert _count_after_exclusion(con) == 1

    def test_empty_domain_in_exclude_applies_globally(self):
        # Empty domain in exclude list means exclude from all domains
        con = _make_db(
            revenue_rows=[
                _row("AHS1", "HSIOUSA"),
                _row("AHS1", "HSIOCHN"),
                _row("AHS1", "HSIOCAN"),
            ],
            exclude_rows=[("", "AHS1")],
        )
        assert _count_after_exclusion(con) == 0

    def test_null_domain_in_exclude_source_treated_as_global(self):
        # NULL domain in raw source → normalised to '' → global exclusion
        con = _make_db(
            revenue_rows=[_row("AHS1", "HSIOUSA")],
            exclude_rows=[(None, "AHS1")],
        )
        assert _count_after_exclusion(con) == 0

    def test_per_domain_exclusion_does_not_affect_other_domains(self):
        con = _make_db(
            revenue_rows=[
                _row("CODE1", "HSIOCHN"),  # excluded (domain matches)
                _row("CODE1", "HSIOUSA"),  # kept (different domain)
            ],
            exclude_rows=[("HSIOCHN", "CODE1")],
        )
        assert _count_after_exclusion(con) == 1

    def test_multiple_domain_specific_rules(self):
        con = _make_db(
            revenue_rows=[
                _row("CODE1", "HSIOCHN"),  # excluded
                _row("CODE2", "HSIOUSA"),  # excluded
                _row("CODE3", "HSIOCAN"),  # kept
            ],
            exclude_rows=[
                ("HSIOCHN", "CODE1"),
                ("HSIOUSA", "CODE2"),
            ],
        )
        assert _count_after_exclusion(con) == 1
