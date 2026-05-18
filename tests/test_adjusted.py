"""
Unit tests for the SQLMesh-driven misship rebuild of `fact_revenue_adjusted`.

Phase 8 moved the adjusted-rebuild SQL into
``src/sqlmesh_project/models/marts/fact_revenue_adjusted.sql``.  Phase 9
preserves these tests by adopting approach (b) from the Phase-9 spec: the
fixture builds a tiny synthetic warehouse (a few hand-crafted rows in
fact_revenue + fact_misship_ledger), then **executes the model SQL directly**
against that warehouse with the @start_ds / @end_ds variables replaced by
literal DATE values.

That gives us:
  * Coverage of the actual SQL that ships to production - identical text path.
  * Sub-second runtime (no SQLMesh Context, no prepare_data, no config load).
  * Full control over the period set, so multi-period scenarios stay isolated
    from any real data/ contents.

The fixture rebuild helper mirrors what SQLMesh INCREMENTAL_BY_TIME_RANGE
does at apply-time for a given (start, end) window: DELETE rows in that
window from the destination table, then INSERT the model query.  The tests
assert the same row-count / row-content invariants the original Phase 3
tests did.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import Path

import pytest

from src import warehouse


# ---------------------------------------------------------------------------
# SQL loading + rendering
# ---------------------------------------------------------------------------

_REPO_ROOT = Path(__file__).resolve().parent.parent
_FACT_REVENUE_ADJUSTED_SQL_PATH = (
    _REPO_ROOT
    / "src"
    / "sqlmesh_project"
    / "models"
    / "marts"
    / "fact_revenue_adjusted.sql"
)


def _strip_model_header(sql: str) -> str:
    """Remove the leading MODEL (...); block from a SQLMesh model file.

    The MODEL block can contain nested parens (e.g. ``kind
    INCREMENTAL_BY_TIME_RANGE (time_column period_start)``), so a plain
    non-greedy regex won't work.  We walk the string by paren depth.
    """
    idx = sql.find("MODEL")
    if idx == -1:
        return sql
    open_paren = sql.find("(", idx)
    if open_paren == -1:
        return sql
    depth = 0
    i = open_paren
    while i < len(sql):
        ch = sql[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                break
        i += 1
    # i points at the matching ')'.  Skip any optional ';' and whitespace.
    j = i + 1
    while j < len(sql) and sql[j] in " \t\r\n;":
        j += 1
    return sql[j:]


def _load_fact_revenue_adjusted_query() -> str:
    """Read fact_revenue_adjusted.sql and strip the MODEL header.

    The file is a SQLMesh model: a ``MODEL (...)`` definition followed by the
    SELECT.  For direct execution we only need the SELECT.  The model also
    references ``stg_misship_ledger`` (a SQLMesh staging view); we substitute
    that with the same logic against ``fact_misship_ledger`` (the underlying
    table) so the tests do not require a SQLMesh project on the synthetic DB.
    """
    text = _FACT_REVENUE_ADJUSTED_SQL_PATH.read_text(encoding="utf-8")
    text = _strip_model_header(text)
    # The model targets main.stg_misship_ledger — rewire to the underlying
    # view we create against fact_misship_ledger so we don't depend on the
    # full SQLMesh staging surface.
    text = text.replace(
        "main.stg_misship_ledger",
        "main.stg_misship_ledger_view",
    )
    return text


def _create_stg_misship_ledger_view(conn) -> None:
    """Create a view matching stg_misship_ledger.sql against fact_misship_ledger.

    Mirrors src/sqlmesh_project/models/staging/stg_misship_ledger.sql so the
    rendered SELECT compiles against a vanilla warehouse without SQLMesh.
    """
    conn.execute(
        """
        CREATE OR REPLACE VIEW main.stg_misship_ledger_view AS
        SELECT
          UPPER(TRIM(CAST(invoice_number AS VARCHAR)))     AS invoice_number,
          NULLIF(UPPER(TRIM(CAST(domain AS VARCHAR))), '') AS domain,
          origin_period,
          deferred_to_period
        FROM main.fact_misship_ledger
        WHERE NULLIF(TRIM(CAST(invoice_number AS VARCHAR)), '') IS NOT NULL
          AND origin_period IS NOT NULL
          AND deferred_to_period IS NOT NULL
        """
    )


def _ensure_fact_revenue_adjusted_table(conn) -> None:
    """Create fact_revenue_adjusted matching the model SELECT's column order.

    Phase 8 leaves this table for SQLMesh to create on first plan/apply.
    The tests need a destination table before any DELETE+INSERT, so we
    bootstrap one whose column order matches the SELECT emitted by
    fact_revenue_adjusted.sql (so positional INSERT-FROM-SELECT works
    cleanly without an explicit column list).
    """
    # Column order taken from the kept/deferred_in CTEs in
    # src/sqlmesh_project/models/marts/fact_revenue_adjusted.sql.
    cols: list[tuple[str, str]] = [
        ("report_period",                   "VARCHAR NOT NULL"),
        ("period_start",                    "DATE"),
        ("inv_yyyymm",                      "VARCHAR"),
        ("inv_date",                        "DATE"),
        ("ord_yyyymm",                      "VARCHAR"),
        ("ord_date",                        "DATE"),
        ("end_cust",                        "VARCHAR"),
        ("bill_to",                         "VARCHAR"),
        ("name",                            "VARCHAR"),
        ("cust_type",                       "VARCHAR"),
        ("order_icoe",                      "VARCHAR"),
        ("sales_order",                     "VARCHAR"),
        ("icoe",                            "VARCHAR"),
        ("customer_po",                     "VARCHAR"),
        ("ord_type",                        "VARCHAR"),
        ("invoice_number",                  "VARCHAR"),
        ("pc",                              "VARCHAR"),
        ("pg",                              "VARCHAR"),
        ("item_group",                      "VARCHAR"),
        ("item_number",                     "VARCHAR"),
        ("pn_nohyphen",                     "VARCHAR"),
        ("customer_item",                   "VARCHAR"),
        ("qty_invoiced",                    "DOUBLE"),
        ("ext_inv_val",                     "DOUBLE"),
        ("ship_to",                         "VARCHAR"),
        ("ship_to_cust",                    "VARCHAR"),
        ("ship_to_country",                 "VARCHAR"),
        ("ship_to_city",                    "VARCHAR"),
        ("so_price",                        "DOUBLE"),
        ("cost",                            "DOUBLE"),
        ("ext_gm",                          "DOUBLE"),
        ("ext_inv_val_original_currency",   "DOUBLE"),
        ("price_original_currency",         "DOUBLE"),
        ("std_cost_original_currency",      "DOUBLE"),
        ("ext_gm_original_currency",        "DOUBLE"),
        ("description",                     "VARCHAR"),
        ("site",                            "VARCHAR"),
        ("emt_supplier",                    "VARCHAR"),
        ("emt_supplier2",                   "VARCHAR"),
        ("emt_type",                        "VARCHAR"),
        ("user_id",                         "VARCHAR"),
        ("item_added",                      "VARCHAR"),
        ("design_group",                    "VARCHAR"),
        ("remarks",                         "VARCHAR"),
        ("exch_rates",                      "DOUBLE"),
        ("domain",                          "VARCHAR"),
        ("currency_original",               "VARCHAR"),
        ("consol_sm_usd",                   "DOUBLE"),
        ("dm_usd",                          "DOUBLE"),
        ("dl",                              "DOUBLE"),
        ("burden",                          "DOUBLE"),
        ("landing",                         "DOUBLE"),
        ("consol_cost",                     "DOUBLE"),
        ("calc_consol_cost",                "DOUBLE"),
        ("calc_sm",                         "DOUBLE"),
        ("diff_cost",                       "DOUBLE"),
        ("tor_total",                       "DOUBLE"),
        ("date_booked",                     "VARCHAR"),
        ("source",                          "VARCHAR"),
        ("oem_re",                          "VARCHAR"),
        ("billto_cust_name_re",             "VARCHAR"),
        ("channel",                         "VARCHAR"),
        ("country_re",                      "VARCHAR"),
        ("wh_re",                           "VARCHAR"),
        ("prod_series_re",                  "VARCHAR"),
        ("item_cost_match_status",          "VARCHAR"),
        ("country_mapping_status",          "VARCHAR"),
        ("oem_mapping_status",              "VARCHAR"),
        ("item_cost_fx_rate",               "DOUBLE"),
        ("item_cost_fx_rate_status",        "VARCHAR"),
        ("item_cost_total_usd_unit",        "DOUBLE"),
        ("load_run_id",                     "VARCHAR"),
        ("loaded_at",                       "TIMESTAMP"),
        ("original_inv_yyyymm",             "VARCHAR"),
        ("misship_flag",                    "INTEGER"),
        ("misship_source_period",           "VARCHAR"),
        ("rebuild_run_id",                  "VARCHAR"),
        ("rebuilt_at",                      "TIMESTAMP"),
    ]

    cols_sql = ",\n        ".join(f"{cn} {ct}" for cn, ct in cols)
    conn.execute(
        f"CREATE TABLE IF NOT EXISTS fact_revenue_adjusted (\n        {cols_sql}\n)"
    )


def _ensure_fact_revenue_table(conn) -> None:
    """Create fact_revenue with the production column shape.

    Phase 8 leaves this to SQLMesh; the tests construct it directly.
    """
    from src.warehouse import _FACT_REVENUE_COLUMNS

    cols_sql = ",\n        ".join(f"{cn} {ct}" for cn, ct in _FACT_REVENUE_COLUMNS)
    conn.execute(
        f"CREATE TABLE IF NOT EXISTS fact_revenue (\n        {cols_sql}\n)"
    )


def _rebuild_adjusted_via_model(conn, periods: list[str]) -> None:
    """Execute fact_revenue_adjusted.sql for the given periods.

    Replicates what SQLMesh INCREMENTAL_BY_TIME_RANGE does for each period:
      1. DELETE rows from fact_revenue_adjusted with period_start in [p, p]
      2. INSERT the model SELECT with @start_ds and @end_ds bound to p.
    """
    _create_stg_misship_ledger_view(conn)
    _ensure_fact_revenue_adjusted_table(conn)
    sel = _load_fact_revenue_adjusted_query()
    for p in periods:
        p_ds = f"{p}-01"
        rendered = sel.replace("@start_ds", f"DATE '{p_ds}'").replace(
            "@end_ds", f"DATE '{p_ds}'"
        )
        conn.execute(
            "DELETE FROM fact_revenue_adjusted "
            "WHERE period_start = CAST(? AS DATE)",
            [p_ds],
        )
        conn.execute(f"INSERT INTO fact_revenue_adjusted {rendered}")


def _rebuild_adjusted(conn, periods, triggered_by_run_id: str) -> None:
    """Test-facing rebuild that mirrors src.adjusted.rebuild_adjusted semantics.

    Runs the model SQL against the synthetic warehouse and writes one
    audit_run row per period with run_type='adjusted_rebuild', matching the
    contract that ``src.run_sqlmesh.run_sqlmesh_transform`` upholds.
    """
    ordered: list[str] = []
    seen: set[str] = set()
    for p in periods:
        if p and p not in seen:
            seen.add(p)
            ordered.append(p)

    _rebuild_adjusted_via_model(conn, ordered)

    for p in ordered:
        n = conn.execute(
            "SELECT COUNT(*) FROM fact_revenue_adjusted WHERE report_period = ?",
            [p],
        ).fetchone()[0]
        rid = str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO audit_run
              (run_id, report_period, run_type, started_at, ended_at,
               rows_deleted, rows_inserted, triggered_by_run_id, notes)
            VALUES (?, ?, 'adjusted_rebuild', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP,
                    0, ?, ?, 'test rebuild')
            """,
            [rid, p, int(n), triggered_by_run_id],
        )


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
    # fact_revenue / fact_revenue_adjusted are SQLMesh-owned in production
    # (created on first plan/apply).  Bootstrap them here for the synthetic
    # warehouse the tests construct.
    _ensure_fact_revenue_table(c)
    _ensure_fact_revenue_adjusted_table(c)
    try:
        yield c
    finally:
        c.close()


# ---------------------------------------------------------------------------
# Helpers - insert synthetic rows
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
    Period A loaded with no misship ledger rows for A -> adjusted is a
    straight pass-through of fact_revenue (same row count, misship_flag=0
    everywhere).
    """
    period = "2026-03"
    _insert_revenue(conn, report_period=period, invoice_number="INV-1")
    _insert_revenue(conn, report_period=period, invoice_number="INV-2")
    _insert_revenue(conn, report_period=period, invoice_number="INV-3")

    _rebuild_adjusted(conn, [period], triggered_by_run_id="t-1")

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
            "SELECT invoice_number FROM fact_revenue_adjusted "
            "WHERE report_period = ?", [period],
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

    _rebuild_adjusted(conn, [period_a, period_b], triggered_by_run_id="t-2")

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
            "SELECT invoice_number FROM fact_revenue_adjusted "
            "WHERE report_period = ?", [period_a],
        ).fetchall()
    }
    assert adj_a_invs == {"INV-A1", "INV-A3"}

    # adjusted[B] = 2 + 1 = 3 (INV-A2 added with misship_flag=1)
    adj_b_rows = conn.execute(
        "SELECT invoice_number, misship_flag, misship_source_period, "
        "       original_inv_yyyymm, inv_yyyymm "
        "FROM fact_revenue_adjusted WHERE report_period = ? "
        "ORDER BY invoice_number",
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
    The rebuild must succeed for both A and B, with adjusted[A] reflecting
    the deferral.  No exception about FINAL status is raised - only
    fact_revenue is locked, not the derived adjusted table.
    """
    period_a, period_b = "2026-02", "2026-03"

    _insert_revenue(conn, report_period=period_a, invoice_number="FA-1")
    _insert_revenue(conn, report_period=period_a, invoice_number="FA-2")

    # Mark A as FINAL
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

    # MUST NOT raise - adjusted is derived
    _rebuild_adjusted(conn, [period_a, period_b], triggered_by_run_id="t-3")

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
        "FROM fact_revenue_adjusted WHERE report_period = ? "
        "ORDER BY invoice_number",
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

    _rebuild_adjusted(conn, [period_a, period_b], triggered_by_run_id=load_run_id)

    breakdown = dict(conn.execute(
        "SELECT run_type, COUNT(*) FROM audit_run GROUP BY run_type"
    ).fetchall())
    assert breakdown.get("load", 0) == 1
    assert breakdown.get("adjusted_rebuild", 0) == 2

    # triggered_by_run_id on the rebuild rows matches the load run_id
    rebuild_rows = conn.execute(
        "SELECT report_period, triggered_by_run_id, rows_inserted "
        "FROM audit_run WHERE run_type = 'adjusted_rebuild' "
        "ORDER BY report_period"
    ).fetchall()
    assert len(rebuild_rows) == 2
    for period, trig, inserted in rebuild_rows:
        assert period in (period_a, period_b)
        assert trig == load_run_id
        assert inserted >= 1
