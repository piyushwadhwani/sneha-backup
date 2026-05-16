"""Analytics page — Gold-layer reporting views from reporting.db."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import streamlit as st

from src.ui.components.status import info_banner, section_header
from src.ui.services.config_service import get_project_root

PROJECT_ROOT = get_project_root()
_MAX_DETAIL_ROWS = 5_000


def _db_path(config: dict) -> Path:
    raw = config.get("paths", {}).get("reporting_db", "data/reporting/reporting.db")
    p = Path(raw)
    return p if p.is_absolute() else PROJECT_ROOT / p


def render(config: dict[str, Any]) -> None:
    section_header(
        "Analytics",
        "Gold-layer reporting views from reporting.db — YTD revenue, customer concentration, and trends.",
    )

    db_path = _db_path(config)
    if not db_path.exists():
        info_banner(
            "Reporting DB not built yet — finalize at least one month and click "
            "<strong>Rebuild</strong> on the Dashboard."
        )
        return

    try:
        import duckdb
        con = duckdb.connect(str(db_path), read_only=True)
    except Exception as exc:
        st.error(f"Could not open reporting.db: {exc}")
        return

    try:
        # ── Finalization toggle ───────────────────────────────────────────────
        include_unfinalized = st.toggle(
            "Include non-finalized months",
            value=True,
            help="When off, only months loaded from finalized/ sources are shown.",
        )
        finalized_only = not include_unfinalized

        # Warning banner when non-finalized months are visible
        if include_unfinalized:
            try:
                unfin_count = con.execute(
                    "SELECT COUNT(DISTINCT finalized_yyyymm) "
                    "FROM curated_revenue_ytd WHERE is_finalized = FALSE"
                ).fetchone()[0]
                if unfin_count > 0:
                    st.warning(
                        f"{unfin_count} month(s) shown are unfinalized — data may change."
                    )
            except Exception:
                pass

        tab1, tab2, tab3 = st.tabs(
            ["📊 YTD Revenue", "🎯 Customer Concentration", "📈 Trend"]
        )
        with tab1:
            _tab_ytd_revenue(con, finalized_only)
        with tab2:
            _tab_concentration(con, finalized_only)
        with tab3:
            _tab_trend(con, finalized_only)
    finally:
        con.close()


# ── Tab: YTD Revenue ──────────────────────────────────────────────────────────

def _tab_ytd_revenue(con, finalized_only: bool) -> None:
    st.subheader("Revenue by Month")

    fin_cond = "is_finalized = TRUE" if finalized_only else ""

    try:
        where = f"WHERE {fin_cond}" if fin_cond else ""
        df_monthly = con.execute(f"""
            SELECT
                finalized_yyyymm,
                SUM(total_ext_inv_val) AS total_revenue
            FROM trend_revenue_by_month
            {where}
            GROUP BY finalized_yyyymm
            ORDER BY finalized_yyyymm
        """).df()
        if not df_monthly.empty:
            st.bar_chart(
                df_monthly.set_index("finalized_yyyymm")["total_revenue"],
                use_container_width=True,
            )
    except Exception as exc:
        st.warning(f"Could not load revenue by month: {exc}")

    st.divider()
    st.subheader("Transaction Detail — curated_revenue_ytd")

    oem_options: list = []
    ig_options: list = []
    try:
        oem_options = [
            r[0] for r in con.execute(
                "SELECT DISTINCT oem_re FROM curated_revenue_ytd "
                "WHERE oem_re IS NOT NULL ORDER BY oem_re"
            ).fetchall()
        ]
    except Exception:
        pass
    try:
        ig_options = [
            r[0] for r in con.execute(
                "SELECT DISTINCT item_group FROM curated_revenue_ytd "
                "WHERE item_group IS NOT NULL ORDER BY item_group"
            ).fetchall()
        ]
    except Exception:
        pass

    fcol1, fcol2 = st.columns(2)
    selected_oem = fcol1.multiselect("Customer OEM", oem_options, key="ytd_oem")
    selected_pg  = fcol2.multiselect("Product Group", ig_options, key="ytd_pg")

    conditions: list[str] = []
    if fin_cond:
        conditions.append(fin_cond)
    if selected_oem:
        vals = ", ".join(f"'{v}'" for v in selected_oem)
        conditions.append(f"oem_re IN ({vals})")
    if selected_pg:
        vals = ", ".join(f"'{v}'" for v in selected_pg)
        conditions.append(f"item_group IN ({vals})")
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    try:
        total_rows = con.execute(
            f"SELECT COUNT(*) FROM curated_revenue_ytd {where}"
        ).fetchone()[0]
        df = con.execute(
            f"SELECT * FROM curated_revenue_ytd {where} "
            f"ORDER BY end_cust, inv_date LIMIT {_MAX_DETAIL_ROWS}"
        ).df()

        if total_rows > _MAX_DETAIL_ROWS:
            st.caption(
                f"Showing {_MAX_DETAIL_ROWS:,} of {total_rows:,} rows. "
                "Use filters to narrow results."
            )
        else:
            st.caption(f"{total_rows:,} rows")

        st.dataframe(df, use_container_width=True)
    except Exception as exc:
        st.error(f"Could not load YTD revenue detail: {exc}")


# ── Tab: Customer Concentration ───────────────────────────────────────────────

def _tab_concentration(con, finalized_only: bool) -> None:
    st.subheader("Customer Revenue Concentration")
    st.caption(
        "Top-N customers by revenue share per month. "
        "Cumulative % shows how concentrated revenue is across the top customers."
    )

    n = st.slider("Top N customers per month", min_value=5, max_value=50, value=10, step=5)

    fin_cond  = "AND is_finalized = TRUE" if finalized_only else ""

    try:
        df = con.execute(f"""
            SELECT * FROM (
                SELECT
                    *,
                    ROW_NUMBER() OVER (
                        PARTITION BY finalized_yyyymm
                        ORDER BY cust_ext_inv_val DESC
                    ) AS rank
                FROM trend_customer_con
                WHERE 1=1 {fin_cond}
            ) t
            WHERE rank <= {n}
            ORDER BY finalized_yyyymm, rank
        """).df()

        if df.empty:
            st.info("No concentration data available.")
            return

        st.dataframe(
            df.drop(columns=["rank"], errors="ignore"),
            use_container_width=True,
            column_config={
                "cust_ext_inv_val": st.column_config.NumberColumn(
                    "Revenue (USD)", format="$%,.0f"
                ),
                "cust_consol_sm": st.column_config.NumberColumn(
                    "Consol SM (USD)", format="$%,.0f"
                ),
                "month_total_ext_inv_val": st.column_config.NumberColumn(
                    "Month Total (USD)", format="$%,.0f"
                ),
                "revenue_concentration_pct": st.column_config.NumberColumn(
                    "Revenue %", format="%.2f%%"
                ),
                "cumulative_concentration_pct": st.column_config.NumberColumn(
                    "Cumulative %", format="%.2f%%"
                ),
            },
        )
    except Exception as exc:
        st.error(f"Could not load concentration data: {exc}")


# ── Tab: Trend ────────────────────────────────────────────────────────────────

def _tab_trend(con, finalized_only: bool) -> None:
    st.subheader("Revenue Trend by Dimension")

    dim_options = {
        "Customer OEM":   "oem_re",
        "Product Series": "prod_series_re",
        "Warehouse":      "wh_re",
    }

    dim_label = st.selectbox("Group by", list(dim_options.keys()), key="trend_dim")
    dim_col   = dim_options[dim_label]

    fin_cond = "AND is_finalized = TRUE" if finalized_only else ""

    try:
        dim_values = [
            r[0] for r in con.execute(
                f"SELECT DISTINCT {dim_col} FROM trend_revenue_by_month "
                f"WHERE {dim_col} IS NOT NULL {fin_cond} ORDER BY {dim_col}"
            ).fetchall()
        ]
    except Exception as exc:
        st.error(f"Could not load dimension values: {exc}")
        return

    default = dim_values[:10] if len(dim_values) > 10 else dim_values
    selected = st.multiselect(
        f"{dim_label} values",
        dim_values,
        default=default,
        key="trend_values",
    )

    if not selected:
        st.info("Select at least one value to display.")
        return

    vals = ", ".join(f"'{v}'" for v in selected)
    try:
        df = con.execute(f"""
            SELECT
                finalized_yyyymm,
                {dim_col}              AS dimension,
                SUM(total_ext_inv_val) AS revenue
            FROM trend_revenue_by_month
            WHERE {dim_col} IN ({vals}) {fin_cond}
            GROUP BY finalized_yyyymm, {dim_col}
            ORDER BY finalized_yyyymm, {dim_col}
        """).df()

        if df.empty:
            st.info("No data for the selected filters.")
            return

        df_pivot = (
            df.pivot(index="finalized_yyyymm", columns="dimension", values="revenue")
            .fillna(0)
        )
        st.line_chart(df_pivot, use_container_width=True)
        st.caption("Ext Inv Val (USD) by month")

        with st.expander("Raw data"):
            st.dataframe(df, use_container_width=True)

    except Exception as exc:
        st.error(f"Could not load trend data: {exc}")
