// staging/map_item_cost
// Source: dim_item_cost (SCD-2 dim maintained by src/load.py).
// Per-item cost lookup by warehouse code (ASCA, FOC, IND, VIE).
// Filters dim rows valid in ReportPeriod and dedupes on (warehouse_code, item_number).
//
// SQL: src/sqlmesh_project/models/staging/map_item_cost.sql
let
    Source = LoadTable("dim_item_cost"),

    Typed = Table.TransformColumnTypes(Source, {
                {"warehouse_code",         type text},
                {"item_number",            type text},
                {"consol_usd_dm_unit",     type number},
                {"consol_usd_dl_unit",     type number},
                {"consol_usd_burden_unit", type number},
                {"tor_landing_unit",       type number},
                {"tor_total_unit",         type number},
                {"valid_from_period",      type text},
                {"valid_to_period",        type text}
            }),

    PeriodFiltered = Table.SelectRows(Typed, each
        ReportPeriod >= [valid_from_period]
        and ([valid_to_period] = null or ReportPeriod <= [valid_to_period])
    ),

    Normalized = Table.TransformColumns(PeriodFiltered, {
                     {"warehouse_code", each Text.Upper(Text.Trim(_)), type text},
                     {"item_number",    each Text.Upper(Text.Trim(_)), type text}
                 }),

    NotEmpty = Table.SelectRows(Normalized, each
                  [warehouse_code] <> null and [warehouse_code] <> ""
                  and [item_number] <> null and [item_number] <> ""
              ),

    Deduped = Table.Distinct(NotEmpty, {"warehouse_code", "item_number"}),

    Final = Table.SelectColumns(Deduped, {
                "warehouse_code", "item_number",
                "consol_usd_dm_unit", "consol_usd_dl_unit", "consol_usd_burden_unit",
                "tor_landing_unit",   "tor_total_unit"
            })
in
    Final
