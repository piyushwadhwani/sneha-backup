# Power Query M port of the SQLMesh pipeline

This folder contains a Power Query M (Power BI / Dataflow Gen 2) translation of
the SQL transformation layer in `src/sqlmesh_project/`. Each SQLMesh model maps
1:1 to a `.pq` file holding a single M query.

## Scope and non-scope

**In scope (translated to M):**
- All 12 staging models (`map_*`, `stg_*`)
- All 13 marts models (`fact_*`, `curated_*`, `mart_*`, `ytd_*`) - Phase 2
- All 2 validation models - Phase 2
- All 8 report models - Phase 2

**Not translated (and why):**
- `src/download*.py` - data acquisition lives outside the warehouse layer
- `src/load.py` SCD-2 diff - Power Query is stateless and cannot replicate
  SCD-2 close/insert semantics. Continue running `python -m src.load` to
  maintain `dim_item_cost`, `dim_item_group_mapping`, `dim_billto_exclude`,
  `dim_cust_type_mapping` in `data/warehouse.duckdb` (or in your Lakehouse).
  The M port reads those tables as flat inputs.

## Directory layout

```
powerbi/
  README.md                    (this file)
  _helpers/
    LoadTable.pq               source-abstraction function (CSV/Excel/Lakehouse)
    Parameters.pq              named parameters: SourceMode, ReportPeriod, paths
  staging/                     12 queries
  marts/                       13 queries (phase 2)
  validation/                  2 queries (phase 2)
  reports/                     8 queries (phase 2)
```

## Source-mode parameter

The M port supports two source modes, selected by the `SourceMode` parameter:

| Mode       | Reads from                                                |
| ---------- | --------------------------------------------------------- |
| `csv`      | Local CSV/Excel files (mirrors the SQLMesh `raw_*` inputs)|
| `lakehouse`| Fabric Lakehouse tables (`raw_*` and `dim_*`)             |

`LoadTable("raw_revenue")` resolves to the correct source automatically. Models
never hard-code paths or connections.

## Importing into Power BI Desktop

1. Open Power BI Desktop -> **Home -> Transform data** to launch Power Query.
2. **Home -> Manage Parameters -> New Parameter** for each parameter in
   `_helpers/Parameters.pq` (start with `SourceMode = "csv"` for local testing).
3. **Home -> New Source -> Blank Query** -> **View -> Advanced Editor** -> paste
   the contents of `_helpers/LoadTable.pq`. Rename the query to `LoadTable`.
4. Repeat (Blank Query + Advanced Editor) for each `staging/*.pq` file. Use the
   filename (minus `.pq`) as the query name - e.g. `map_item_cost_fx_rates`.
5. Disable load for `LoadTable` and the staging queries that downstream marts
   reference but you don't need as model tables (right-click -> Enable load).

## Importing into Dataflow Gen 2 (Fabric)

1. Create a new Dataflow Gen 2 in your workspace.
2. **Home -> Get data -> Blank query** for each file. Paste the M into the
   Advanced editor.
3. Set the dataflow's data destination to your Lakehouse / Warehouse - each
   query becomes a managed entity.
4. Set `SourceMode = "lakehouse"` and configure the `LakehouseWorkspace` /
   `LakehouseName` parameters before the first refresh.

## Validation checklist

After importing the staging queries, validate against the SQLMesh outputs:

```sql
-- In DuckDB / Lakehouse, compare row counts and key columns
SELECT 'map_item_cost_fx_rates', COUNT(*) FROM main.map_item_cost_fx_rates;
SELECT 'stg_revenue',            COUNT(*) FROM main.stg_revenue;
SELECT 'stg_item_cost',          COUNT(*) FROM main.stg_item_cost;
-- ... etc
```

Compare against the Power BI query previews (Power Query shows row counts in
the bottom status bar).

## Known differences from the SQL

| Difference | Reason |
| --- | --- |
| `ROUND(x, 5)` -> `Number.Round(x, 5)` | M's banker's rounding may differ from DuckDB's half-away-from-zero. For `tor_landing_unit` and `tor_total_unit`, monetary impact is at the 5th decimal place - negligible. |
| `ROW_NUMBER() OVER (PARTITION BY k ORDER BY (SELECT NULL))` -> `Table.Distinct(t, {k})` | Same semantics: keep one row per partition key. M does not have a stable "no-op" order, so explicit `ORDER BY` clauses (e.g. `stg_item_cost`'s `item_cost_rank`) preserve the SQL ordering exactly. |
| `TRY_CAST` -> typed conversion via `Table.TransformColumnTypes` | Invalid values become `null` in both. |
| `@period` SQLMesh macro -> `ReportPeriod` parameter | Same value, propagated through `LoadTable`'s SCD filter where applicable. |
