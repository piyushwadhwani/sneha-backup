"""
Unit tests for `src.adjusted.rebuild_adjusted` — Phase 3 of the
database-transformation initiative.

These tests build a tiny synthetic warehouse (a few hand-crafted rows in
fact_revenue + fact_misship_ledger) so they run in well under 5 seconds.
The full pipeline is never invoked; the load.py integration is tested by
exercising rebuild_adjusted directly with a known triggered_by_run_id,
which is exactly what load.py does after its transaction commits.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import Path

import pytest

from src import warehouse
from src.adjusted import rebuild_adjusted


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def warehouse_path(tmp_path: Path) -> Path:
    """A fresh duckdb file under tmp_path/warehouse.duckdb."""
    return tmp_path / "warehouse.duckdb"


@pytest.fixture
def conn(warehouse_path: Path):
    """Open a connection with schema initialised."""
    import duckdb

    c = duckdb.connect(str(warehouse_path))
    warehouse.init_schema(c)
    try:
        yield c
    finally:
        c.close()


# ---------------------------------------------------------------------------
# Helpers — insert synthetic rows
# ---------------------------------------------------------------------------

def _insert_revenue(
    conn,
    *,
    report_period: str,
    invoice_number: str,
    domain: str = "HSIOUSA",
    qty: float = 10.0,
    ext_inv_val: float = 100.0,
    item_number: str = "ITEM-A",
    end_cust: str = "CUST-1",
) -> None:
    """Insert a minimal fact_revenue row.  Unspecified columns are NULL."""
    inv_yyyymm = report_period.replace("-", "")
    conn.execute(
        """
        INSERT INTO fact_revenue
          (report_period, inv_yyyymm, invoice_number, domain, end_cust,
           item_number, qty_invoiced, ext_inv_val, load_run_id, loaded_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        """,
        [report_period, inv_yyyymm, invoice_number, domain, end_cust,
         item_number, qty, ext_inv_val, "test-run"],
    )


def _insert_ledger(
    conn,
    *,
    invoice_number: str,
    domain: str,
    origin_period: str,
    deferred_to_period: str,
    source_period: str | None = None,
) -> None:
    """Insert a minimal fact_misship_ledger row."""
    src = source_period or origin_period
    conn.execute(
        """
        INSERT INTO fact_misship_ledger
          (report_period, invoice_number, domain,
           original_inv_yyyymm, effective_inv_yyyymm,
           origin_period, deferred_to_period,
           reason, notes, source_month_yyyymm, load_run_id, loaded_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, '', '', ?, ?, ?)
        """,
        [
            src, invoice_number.upper(), domain.upper(),
            origin_period, deferred_to_period,
            origin_period, deferred_to_period,
            src.replace("-", ""),
            "test-run", datetime.now(),
        ],
    )


def _seed_load_audit(conn, period: str, run_id: str) -> None:
    """Simulate the audit_run row that load.py writes for run_type='load'."""
    conn.execute(
        """
        INSERT INTO audit_run
          (run_id, report_period, run_type, started_at, ended_at,
           rows_deleted, rows_inserted, notes)
        VALUES (?, ?, 'load', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 0, 0, 'test')
        """,
        [run_id, period],
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_no_misship_passthrough(conn):
    """
    Period A loaded with no misship ledger rows for A → adjusted is a
    straight pass-through of fact_revenue (same row count, misship_flag=0
    everywhere).
    """
    period = "2026-03"
    _insert_revenue(conn, report_period=period, invoice_number="INV-1")
    _insert_revenue(conn, report_period=period, invoice_number="INV-2")
    _insert_revenue(conn, report_period=period, invoice_number="INV-3")

    rebuild_adjusted(conn, [period], triggered_by_run_id="t-1")

    n_rev = conn.execute(
        "SELECT COUNT(*) FROM fact_revenue WHERE report_period = ?", [period]
    ).fetchone()[0]
    n_adj = conn.execute(
        "SELECT COUNT(*) FROM fact_revenue_adjusted WHERE report_period = ?",
        [period],
    ).fetchone()[0]
    assert n_rev == n_adj == 3

    n_flagged = conn.execute(
        "SELECT COUNT(*) FROM fact_revenue_adjusted "
        "WHERE report_period = ? AND misship_flag = 1",
        [period],
    ).fetchone()[0]
    assert n_flagged == 0

    # Invoice set matches
    rev_invs = {
        r[0] for r in conn.execute(
            "SELECT invoice_number FROM fact_revenue WHERE report_period = ?",
            [period],
        ).fetchall()
    }
    adj_invs = {
        r[0] for r in conn.execute(
            "SELECT invoice_number FROM fact_revenue_adjusted WHERE report_period = ?",
            [period],
        ).fetchall()
    }
    assert rev_invs == adj_invs


def test_cross_period_deferral(conn):
    """
    Period A has 3 invoices; one is deferred to period B (which has 2
    invoices of its own).

      adjusted[A] = A's row count - 1 (deferred-out row removed)
      adjusted[B] = B's row count + 1 (deferred-in row added)

    fact_revenue itself is unchanged.
    """
    period_a, period_b = "2026-03", "2026-04"

    # Period A: 3 invoices, one (INV-A2) will be deferred to B
    _insert_revenue(conn, report_period=period_a, invoice_number="INV-A1")
    _insert_revenue(conn, report_period=period_a, invoice_number="INV-A2",
                    ext_inv_val=250.0, item_number="ITEM-X")
    _insert_revenue(conn, report_period=period_a, invoice_number="INV-A3")

    # Period B: 2 invoices
    _insert_revenue(conn, report_period=period_b, invoice_number="INV-B1")
    _insert_revenue(conn, report_period=period_b, invoice_number="INV-B2")

    # Ledger: INV-A2 deferred from A to B
    _insert_ledger(
        conn,
        invoice_number="INV-A2", domain="HSIOUSA",
        origin_period=period_a, deferred_to_period=period_b,
        source_period=period_b,
    )

    rebuild_adjusted(conn, [period_a, period_b], triggered_by_run_id="t-2")

    # fact_revenue unchanged for A
    rev_a = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(ext_inv_val), 0) FROM fact_revenue "
        "WHERE report_period = ?", [period_a],
    ).fetchone()
    assert rev_a == (3, 100.0 + 250.0 + 100.0)

    # adjusted[A] = 3 - 1 = 2 (INV-A2 removed)
    adj_a = conn.execute(
        "SELECT COUNT(*) FROM fact_revenue_adjusted WHERE report_period = ?",
        [period_a],
    ).fetchone()[0]
    assert adj_a == 2, f"adjusted[A] should be 2, got {adj_a}"

    adj_a_invs = {
        r[0] for r in conn.execute(
            "SELECT invoice_number FROM fact_revenue_adjusted WHERE report_period = ?",
            [period_a],
        ).fetchall()
    }
    assert adj_a_invs == {"INV-A1", "INV-A3"}

    # adjusted[B] = 2 + 1 = 3 (INV-A2 added with misship_flag=1)
    adj_b_rows = conn.execute(
        "SELECT invoice_number, misship_flag, misship_source_period, "
        "       original_inv_yyyymm, inv_yyyymm "
        "FROM fact_revenue_adjusted WHERE report_period = ? ORDER BY invoice_number",
        [period_b],
    ).fetchall()
    assert len(adj_b_rows) == 3

    deferred = [r for r in adj_b_rows if r[1] == 1]
    assert len(deferred) == 1
    inv, flag, src_period, orig_yyyymm, eff_yyyymm = deferred[0]
    assert inv == "INV-A2"
    assert flag == 1
    assert src_period == period_a
    assert orig_yyyymm == period_a.replace("-", "")   # '202603'
    assert eff_yyyymm == period_b.replace("-", "")    # '202604'

    # Other B rows are not flagged
    for r in adj_b_rows:
        if r[0] != "INV-A2":
            assert r[1] == 0
            assert r[2] is None


def test_finalized_period_adjusted_still_rebuilds(conn):
    """
    A is FINAL; B loaded later with a ledger row deferring an A row to B.
    rebuild_adjusted must succeed for both A and B, with adjusted[A] reflecting
    the deferral.  No exception about FINAL status is raised — only
    fact_revenue is locked, not the derived adjusted table.
    """
    period_a, period_b = "2026-02", "2026-03"

    _insert_revenue(conn, report_period=period_a, invoice_number="FA-1")
    _insert_revenue(conn, report_period=period_a, invoice_number="FA-2")

    # Mark A as FINAL (Phase 4 builds the finalize verb; for now we UPDATE
    # control_period directly).
    conn.execute(
        """
        INSERT INTO control_period (report_period, status, updated_at)
        VALUES (?, 'FINAL', CURRENT_TIMESTAMP)
        """,
        [period_a],
    )

    # Sanity: fact_revenue writes to A would now fail
    with pytest.raises(ValueError, match="FINAL"):
        warehouse.assert_writable(conn, period_a)

    _insert_revenue(conn, report_period=period_b, invoice_number="FB-1")
    _insert_ledger(
        conn,
        invoice_number="FA-1", domain="HSIOUSA",
        origin_period=period_a, deferred_to_period=period_b,
        source_period=period_b,
    )

    # MUST NOT raise — adjusted is derived
    rebuild_adjusted(conn, [period_a, period_b], triggered_by_run_id="t-3")

    # fact_revenue for A is untouched
    rev_a = conn.execute(
        "SELECT COUNT(*) FROM fact_revenue WHERE report_period = ?", [period_a],
    ).fetchone()[0]
    assert rev_a == 2

    # adjusted[A] lost FA-1 (deferred out)
    adj_a = conn.execute(
        "SELECT invoice_number FROM fact_revenue_adjusted WHERE report_period = ? "
        "ORDER BY invoice_number",
        [period_a],
    ).fetchall()
    assert adj_a == [("FA-2",)]

    # adjusted[B] now has FA-1 marked deferred-in
    adj_b = conn.execute(
        "SELECT invoice_number, misship_flag, misship_source_period "
        "FROM fact_revenue_adjusted WHERE report_period = ? ORDER BY invoice_number",
        [period_b],
    ).fetchall()
    assert sorted(adj_b) == sorted([("FA-1", 1, period_a), ("FB-1", 0, None)])


def test_audit_trail(conn):
    """
    After a rebuild that touches 2 periods, audit_run should contain
    exactly 2 'adjusted_rebuild' rows with matching triggered_by_run_id
    (plus any 'load' rows we seed for context).
    """
    period_a, period_b = "2026-03", "2026-04"
    _insert_revenue(conn, report_period=period_a, invoice_number="A-1")
    _insert_revenue(conn, report_period=period_b, invoice_number="B-1")

    load_run_id = str(uuid.uuid4())
    _seed_load_audit(conn, period_a, load_run_id)

    rebuild_adjusted(conn, [period_a, period_b], triggered_by_run_id=load_run_id)

    breakdown = dict(conn.execute(
        "SELECT run_type, COUNT(*) FROM audit_run GROUP BY run_type"
    ).fetchall())
    assert breakdown.get("load", 0) == 1
    assert breakdown.get("adjusted_rebuild", 0) == 2

    # triggered_by_run_id on the rebuild rows matches the load run_id
    rebuild_rows = conn.execute(
        "SELECT report_period, triggered_by_run_id, rows_inserted "
        "FROM audit_run WHERE run_type = 'adjusted_rebuild' ORDER BY report_period"
    ).fetchall()
    assert len(rebuild_rows) == 2
    for period, trig, inserted in rebuild_rows:
        assert period in (period_a, period_b)
        assert trig == load_run_id
        assert inserted >= 1
