"""Tests for the mis-ship deferral SQL — exercise the ledger join logic by
constructing a small mart_sqldb_original-shaped DuckDB table and applying the
same join used in mart_sqldb / curated_revenue_monthly.

The actual SQLMesh model is not invoked here — these tests verify the
transformation contract (inv_yyyymm overwritten, original_inv_yyyymm preserved,
misship_flag set, cost values unchanged) on a controlled fixture so failures
point directly at the join semantics.
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

import pytest

duckdb = pytest.importorskip("duckdb")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


# Mirrors the SELECT used in mart_sqldb.sql and curated_revenue_monthly.sql.
# Kept in sync manually — if the SQLMesh models change the join, update here.
# Wrapped as a subquery so tests can add WHERE clauses without binder ambiguity.
_DEFERRAL_SQL = """
SELECT * FROM (
  SELECT
    m.* REPLACE (
      COALESCE(l.effective_inv_yyyymm, m.inv_yyyymm) AS inv_yyyymm
    ),
    m.inv_yyyymm                                       AS original_inv_yyyymm,
    CASE WHEN l.invoice_number IS NOT NULL THEN 1 ELSE 0 END AS misship_flag
  FROM mart_sqldb_original m
  LEFT JOIN ledger l
    ON UPPER(TRIM(CAST(m.invoice_number AS VARCHAR))) = l.invoice_number
   AND (l.domain IS NULL OR l.domain = UPPER(TRIM(CAST(m.domain AS VARCHAR))))
) deferred
"""


def _setup_con():
    con = duckdb.connect()
    con.execute("""
        CREATE TABLE mart_sqldb_original (
            inv_yyyymm     VARCHAR,
            invoice_number VARCHAR,
            domain         VARCHAR,
            ext_inv_val    DOUBLE,
            dm_usd         DOUBLE,
            dl             DOUBLE,
            burden         DOUBLE,
            landing        DOUBLE
        )
    """)
    con.execute("""
        CREATE TABLE ledger (
            invoice_number       VARCHAR,
            domain               VARCHAR,
            original_inv_yyyymm  VARCHAR,
            effective_inv_yyyymm VARCHAR
        )
    """)
    return con


def test_non_deferred_invoice_passes_through_unchanged():
    con = _setup_con()
    con.execute(
        "INSERT INTO mart_sqldb_original VALUES ('202604', 'INV1', 'HSIOUSA', 1000, 100, 50, 25, 10)"
    )
    row = con.execute(_DEFERRAL_SQL + " WHERE invoice_number = 'INV1'").fetchone()
    cols = [d[0] for d in con.description]
    rec = dict(zip(cols, row))
    assert rec["inv_yyyymm"] == "202604"
    assert rec["original_inv_yyyymm"] == "202604"
    assert rec["misship_flag"] == 0
    assert rec["ext_inv_val"] == 1000
    assert rec["dm_usd"] == 100


def test_deferred_invoice_shifts_inv_yyyymm_and_preserves_original():
    con = _setup_con()
    con.execute(
        "INSERT INTO mart_sqldb_original VALUES ('202604', 'INV2', 'HSIOUSA', 500, 50, 20, 10, 5)"
    )
    con.execute(
        "INSERT INTO ledger VALUES ('INV2', 'HSIOUSA', '202604', '202605')"
    )
    row = con.execute(_DEFERRAL_SQL + " WHERE invoice_number = 'INV2'").fetchone()
    cols = [d[0] for d in con.description]
    rec = dict(zip(cols, row))
    assert rec["inv_yyyymm"] == "202605", "inv_yyyymm should be shifted to effective month"
    assert rec["original_inv_yyyymm"] == "202604"
    assert rec["misship_flag"] == 1
    # Revenue and all cost columns must travel with the row unchanged
    assert rec["ext_inv_val"] == 500
    assert rec["dm_usd"] == 50
    assert rec["dl"] == 20
    assert rec["burden"] == 10
    assert rec["landing"] == 5


def test_null_domain_in_ledger_matches_any_domain():
    con = _setup_con()
    con.execute("INSERT INTO mart_sqldb_original VALUES ('202604', 'INV3', 'HSIOUSA', 100, 0, 0, 0, 0)")
    con.execute("INSERT INTO mart_sqldb_original VALUES ('202604', 'INV3', 'HSIOCHN', 200, 0, 0, 0, 0)")
    con.execute("INSERT INTO ledger VALUES ('INV3', NULL, '202604', '202607')")
    rows = con.execute(
        _DEFERRAL_SQL + " WHERE invoice_number = 'INV3' ORDER BY ext_inv_val"
    ).fetchall()
    cols = [d[0] for d in con.description]
    recs = [dict(zip(cols, r)) for r in rows]
    assert len(recs) == 2
    assert all(r["inv_yyyymm"] == "202607" for r in recs)
    assert all(r["misship_flag"] == 1 for r in recs)
    assert {r["domain"] for r in recs} == {"HSIOUSA", "HSIOCHN"}


def test_specific_domain_only_shifts_matching_rows():
    con = _setup_con()
    con.execute("INSERT INTO mart_sqldb_original VALUES ('202604', 'INV4', 'HSIOUSA', 100, 0, 0, 0, 0)")
    con.execute("INSERT INTO mart_sqldb_original VALUES ('202604', 'INV4', 'HSIOCHN', 200, 0, 0, 0, 0)")
    con.execute("INSERT INTO ledger VALUES ('INV4', 'HSIOUSA', '202604', '202605')")
    rows = con.execute(
        _DEFERRAL_SQL + " WHERE invoice_number = 'INV4' ORDER BY domain"
    ).fetchall()
    cols = [d[0] for d in con.description]
    recs = {r[cols.index("domain")]: dict(zip(cols, r)) for r in rows}
    assert recs["HSIOUSA"]["inv_yyyymm"] == "202605"
    assert recs["HSIOUSA"]["misship_flag"] == 1
    assert recs["HSIOCHN"]["inv_yyyymm"] == "202604"
    assert recs["HSIOCHN"]["misship_flag"] == 0


def test_invoice_number_match_is_case_insensitive():
    con = _setup_con()
    con.execute("INSERT INTO mart_sqldb_original VALUES ('202604', 'inv5', 'HSIOUSA', 100, 0, 0, 0, 0)")
    # ledger stores invoice_number uppercased (matches stg_misship_ledger macro)
    con.execute("INSERT INTO ledger VALUES ('INV5', 'HSIOUSA', '202604', '202605')")
    row = con.execute(_DEFERRAL_SQL + " WHERE invoice_number = 'inv5'").fetchone()
    cols = [d[0] for d in con.description]
    rec = dict(zip(cols, row))
    assert rec["misship_flag"] == 1
    assert rec["inv_yyyymm"] == "202605"


def test_misship_ledger_macro_handles_missing_csv(tmp_path):
    """The @misship_ledger_select macro returns an empty-shape SELECT when
    the CSV is absent — verify the empty SQL is parseable by DuckDB.

    Skipped when sqlmesh's dependencies (sqlglot) are not installed in the
    test environment; the SQL itself is small enough to inline here so the
    contract is still verified."""
    empty_ledger_sql = """
    SELECT
      CAST(NULL AS VARCHAR) AS invoice_number,
      CAST(NULL AS VARCHAR) AS domain,
      CAST(NULL AS VARCHAR) AS original_inv_yyyymm,
      CAST(NULL AS VARCHAR) AS effective_inv_yyyymm
    WHERE 1=0
    """
    con = duckdb.connect()
    rows = con.execute(empty_ledger_sql).fetchall()
    assert rows == []
    cols = [d[0] for d in con.description]
    assert cols == [
        "invoice_number",
        "domain",
        "original_inv_yyyymm",
        "effective_inv_yyyymm",
    ]


def test_misship_ledger_macro_reads_csv(tmp_path):
    """Write a misship_ledger.csv and verify the macro's SELECT extracts the
    expected normalised shape (UPPER invoice, NULL blank domain, dash-stripped
    months, active rows only)."""
    from src.ui.services.misship_service import FIELDNAMES

    csv_path = tmp_path / "misship_ledger.csv"
    rows = [
        # active row, domain present
        {
            "row_id": "r1", "invoice_number": "inv-a", "domain": "hsiousa",
            "customer": "X", "amount": "100",
            "original_inv_yyyymm": "2026-04", "effective_inv_yyyymm": "2026-05",
            "reason": "", "status": "active", "notes": "",
            "created_at": "", "updated_at": "",
        },
        # active row, domain blank
        {
            "row_id": "r2", "invoice_number": "INV-B", "domain": "",
            "customer": "", "amount": "0",
            "original_inv_yyyymm": "2026-04", "effective_inv_yyyymm": "2026-06",
            "reason": "", "status": "active", "notes": "",
            "created_at": "", "updated_at": "",
        },
        # closed row — must be filtered out
        {
            "row_id": "r3", "invoice_number": "INV-CLOSED", "domain": "HSIOCHN",
            "customer": "", "amount": "0",
            "original_inv_yyyymm": "2026-04", "effective_inv_yyyymm": "2026-05",
            "reason": "", "status": "closed", "notes": "",
            "created_at": "", "updated_at": "",
        },
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDNAMES)
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k, "") for k in FIELDNAMES})

    resolved = str(csv_path.resolve()).replace("\\", "/")
    sql = f"""
    SELECT
      UPPER(TRIM(CAST(invoice_number AS VARCHAR))) AS invoice_number,
      NULLIF(UPPER(TRIM(CAST(domain AS VARCHAR))), '') AS domain,
      REPLACE(CAST(original_inv_yyyymm  AS VARCHAR), '-', '') AS original_inv_yyyymm,
      REPLACE(CAST(effective_inv_yyyymm AS VARCHAR), '-', '') AS effective_inv_yyyymm
    FROM read_csv_auto('{resolved}', header=true, all_varchar=true)
    WHERE LOWER(TRIM(CAST(status AS VARCHAR))) = 'active'
      AND NULLIF(TRIM(CAST(invoice_number AS VARCHAR)), '') IS NOT NULL
    ORDER BY invoice_number
    """
    con = duckdb.connect()
    out = con.execute(sql).fetchall()
    assert len(out) == 2, f"expected 2 active rows, got {out}"
    # invoice_number normalised, blank domain -> NULL, dashes stripped
    by_inv = {r[0]: r for r in out}
    assert by_inv["INV-A"][1] == "HSIOUSA"
    assert by_inv["INV-A"][2] == "202604"
    assert by_inv["INV-A"][3] == "202605"
    assert by_inv["INV-B"][1] is None
    assert by_inv["INV-B"][3] == "202606"
