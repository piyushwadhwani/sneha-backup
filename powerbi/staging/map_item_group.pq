// staging/map_item_group
// Source: dim_item_group_mapping (SCD-2 dim maintained by src/load.py).
// ItemGroupMapping: PC -> PG + Item Group lookup.
// Filters dim rows valid in ReportPeriod and dedupes.
//
// SQL: src/sqlmesh_project/models/staging/map_item_group.sql
let
    Source = LoadTable("dim_item_group_mapping"),

    Typed = Table.TransformColumnTypes(Source, {
                {"pc",                type text},
                {"pg",                type text},
                {"item_group",        type text},
                {"valid_from_period", type text},
                {"valid_to_period",   type text}
            }),

    PeriodFiltered = Table.SelectRows(Typed, each
        ReportPeriod >= [valid_from_period]
        and ([valid_to_period] = null or ReportPeriod <= [valid_to_period])
    ),

    // NULLIF(TRIM(x), '') - empty string -> null
    Normed = Table.AddColumn(
        Table.AddColumn(
            Table.AddColumn(
                PeriodFiltered,
                "pc_norm",
                each let v = [pc] in if v = null then null else (let t = Text.Trim(v) in if t = "" then null else t),
                type text
            ),
            "pg_mapped",
            each let v = [pg] in if v = null then null else (let t = Text.Trim(v) in if t = "" then null else t),
            type text
        ),
        "item_group_mapped",
        each let v = [item_group] in if v = null then null else (let t = Text.Trim(v) in if t = "" then null else t),
        type text
    ),

    PCNotNull = Table.SelectRows(Normed, each [pc_norm] <> null),

    Renamed = Table.RenameColumns(PCNotNull, {{"pc_norm", "pc"}}),
    Selected = Table.SelectColumns(Renamed, {"pc", "pg_mapped", "item_group_mapped"}),
    Distincted = Table.Distinct(Selected)
in
    Distincted
