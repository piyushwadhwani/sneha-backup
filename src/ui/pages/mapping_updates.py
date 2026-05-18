"""Page 2 — Mapping Updates.

One tab per registered SCD dimension. Each tab shows:
  * Current open rows (valid_to_period IS NULL) as a dataframe.
  * Import (.xlsx) / Export (.xlsx) buttons.
  * Pending diff summary vs the working Excel (warehouse.preview_mapping_diff).
  * Apply / Cancel.
  * Mapping history grouped by valid_from_period.
"""
from __future__ import annotations

import io
from pathlib import Path

import pandas as pd
import streamlit as st

from src import warehouse
from src.ui.components import (
    section_title,
    status_pill,
)
from src.ui.services.page_helpers import (
    mappings_dir,
    page_setup,
    require_period,
)

# Lazy import to keep top of module light
from src.load import _MAPPING_REGISTRY  # type: ignore


_TAB_LABELS: dict[str, str] = {
    "dim_customer_mapping":   "Customer",
    "dim_item_mapping":       "Item",
    "dim_account_mapping":    "Account",
    "dim_site_mapping":       "Site",
    "dim_item_group_mapping": "Item Group",
    "dim_item_cost":          "Cost",
    "dim_billto_exclude":     "BillTo Excl",
    "dim_cust_type_mapping":  "Cust Type",
}

# All dim tables (registry + the site one which has no excel file but is in
# the warehouse schema).
_ALL_TABLES = list(_TAB_LABELS.keys())


def _open_rows(conn, table: str, cols: list[str]) -> pd.DataFrame:
    cols_csv = ", ".join(cols)
    return conn.execute(
        f"SELECT {cols_csv}, valid_from_period FROM {table} "
        f"WHERE valid_to_period IS NULL ORDER BY valid_from_period DESC, 1"
    ).fetchdf()


def _history_rows(conn, table: str) -> pd.DataFrame:
    return conn.execute(
        f"SELECT valid_from_period, valid_to_period, COUNT(*) AS rows, "
        f"       source_sha256 "
        f"  FROM {table} "
        f" GROUP BY 1, 2, 4 "
        f" ORDER BY valid_from_period DESC, valid_to_period DESC NULLS FIRST"
    ).fetchdf()


def _spec_for(table: str):
    for spec in _MAPPING_REGISTRY:
        if spec.table == table:
            return spec
    return None


def _render_tab(table: str, period: str, config: dict) -> None:
    spec = _spec_for(table)
    map_dir = mappings_dir(config)
    map_dir.mkdir(parents=True, exist_ok=True)

    # ---------------------- Current open rows ----------------------
    try:
        with warehouse.connect(read_only=True) as conn:
            warehouse.init_schema(conn) if False else None  # read-only; skip
            cols = list(spec.business_keys) + list(spec.attr_cols) if spec \
                   else ["site_code", "site_name", "region", "country"]
            df_open = _open_rows(conn, table, cols)
            df_hist = _history_rows(conn, table)
    except Exception as exc:
        st.warning(f"Could not read {table}: {exc}")
        return

    section_title(f"{_TAB_LABELS[table]} — Current ({len(df_open):,} rows)")
    if df_open.empty:
        st.caption("No open rows yet — import an .xlsx to populate.")
    else:
        st.dataframe(df_open, use_container_width=True, hide_index=True,
                     height=min(380, 60 + 36 * min(len(df_open), 8)))

    # ---------------------- Import / Export ------------------------
    c_imp, c_exp = st.columns(2)
    with c_imp:
        if spec is None:
            st.button("Import .xlsx", disabled=True, use_container_width=True,
                      key=f"mu_imp_{table}",
                      help="No SCD spec registered for this dimension.")
        else:
            uploaded = st.file_uploader(
                f"Import {spec.filename}",
                type=["xlsx"], key=f"mu_imp_{table}",
                label_visibility="collapsed",
            )
            if uploaded is not None:
                target = map_dir / spec.filename
                try:
                    target.write_bytes(uploaded.getbuffer())
                    st.toast(f"Saved {spec.filename}", icon="✓")
                    st.rerun()
                except OSError as exc:
                    st.error(f"Save failed: {exc}")

    with c_exp:
        if df_open.empty:
            st.button("Export", disabled=True, use_container_width=True,
                      key=f"mu_exp_{table}")
        else:
            buf = io.BytesIO()
            try:
                with pd.ExcelWriter(buf, engine="openpyxl") as w:
                    df_open.to_excel(w, sheet_name="current", index=False)
                fname = (spec.filename if spec else f"{table}.xlsx").rsplit(".", 1)[0] \
                        + "_export.xlsx"
                st.download_button(
                    "Export current rows",
                    data=buf.getvalue(),
                    file_name=fname,
                    mime="application/vnd.openxmlformats-officedocument."
                         "spreadsheetml.sheet",
                    use_container_width=True,
                    key=f"mu_exp_btn_{table}",
                )
            except Exception as exc:
                st.error(f"Export failed: {exc}")

    # ---------------------- Pending diff ---------------------------
    section_title("Pending Changes vs current Excel")
    if spec is None:
        st.caption("No diff preview — this dim has no working Excel.")
    else:
        diff_key = f"mu_diff_{period}"
        if diff_key not in st.session_state:
            st.session_state[diff_key] = None
        cached = st.session_state[diff_key]

        bcol1, bcol2 = st.columns([2, 6])
        with bcol1:
            recompute = st.button(
                "Compute diff" if cached is None else "Recompute diff",
                key=f"mu_diff_btn_{table}",
                use_container_width=True,
            )
        with bcol2:
            st.caption("Reads all `mappings/current/*.xlsx` — click to refresh.")

        if recompute:
            try:
                with st.spinner("Computing diff for all dims…"):
                    st.session_state[diff_key] = warehouse.preview_mapping_diff(
                        period, config,
                    )
                cached = st.session_state[diff_key]
            except Exception as exc:
                st.warning(f"Diff preview failed: {exc}")
                cached = {}

        info = (cached or {}).get(table, {}) if cached is not None else None

        if info is None:
            st.caption("Click **Compute diff** above to compare current Excel "
                       "vs warehouse.")
        elif info.get("missing_file"):
            st.info(f"`{spec.filename}` not found under "
                    f"`mappings/current/`. Import to enable diff.")
        else:
            n_new = info.get("new", 0)
            n_chg = info.get("changed", 0)
            n_rem = info.get("removed", 0)
            total = n_new + n_chg + n_rem
            cols = st.columns(3)
            cols[0].metric("New", n_new)
            cols[1].metric("Changed", n_chg)
            cols[2].metric("Removed", n_rem)

            if total == 0:
                status_pill("NO CHANGES", kind="ok")
            else:
                if info.get("new_rows"):
                    with st.expander(f"New rows ({n_new})"):
                        st.dataframe(info["new_rows"], use_container_width=True,
                                     hide_index=True)
                if info.get("changed_rows"):
                    with st.expander(f"Changed rows ({n_chg})"):
                        flat = []
                        for entry in info["changed_rows"]:
                            row = {"key": str(entry["key"])}
                            for k, v in entry["before"].items():
                                row[f"before.{k}"] = v
                            for k, v in entry["after"].items():
                                row[f"after.{k}"] = v
                            flat.append(row)
                        st.dataframe(flat, use_container_width=True, hide_index=True)
                if info.get("removed_rows"):
                    with st.expander(f"Removed rows ({n_rem})"):
                        st.dataframe(info["removed_rows"], use_container_width=True,
                                     hide_index=True)

                a_col, c_col = st.columns(2)
                with a_col:
                    if st.button("Apply Changes", type="primary",
                                 use_container_width=True,
                                 key=f"mu_apply_{table}"):
                        try:
                            with st.spinner("Applying SCD diff…"):
                                warehouse.apply_mapping_diff(period, config)
                            st.success("SCD diff applied for all mappings.")
                            st.rerun()
                        except Exception as exc:
                            st.error(f"apply_mapping_diff failed: {exc}")
                with c_col:
                    st.button("Cancel", use_container_width=True,
                              key=f"mu_cancel_{table}",
                              help="Diff is read-only until Apply — Cancel "
                                   "simply leaves it untouched.")

    # ---------------------- History --------------------------------
    section_title("Mapping History (SCD)")
    if df_hist.empty:
        st.caption("No history yet.")
    else:
        st.dataframe(df_hist, use_container_width=True, hide_index=True,
                     height=min(280, 60 + 36 * min(len(df_hist), 6)))


def render() -> None:
    ctx = page_setup()
    period = require_period()
    if not period:
        return

    section_title("2. Mapping Updates",
                  lead=f"Period {period}  ·  changes apply via SCD")
    tabs = st.tabs([_TAB_LABELS[t] for t in _ALL_TABLES])
    for tab, table in zip(tabs, _ALL_TABLES):
        with tab:
            _render_tab(table, period, ctx["config"])


render()
