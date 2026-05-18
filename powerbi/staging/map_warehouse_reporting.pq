// staging/map_warehouse_reporting
// Source: raw_wh_reporting (mappings/current/wh_reporting_lookup.xlsx).
// EMT_SUPPLIER2 -> WH_RE warehouse reporting label.  Dedupes on emt_supplier2.
//
// SQL: src/sqlmesh_project/models/staging/map_warehouse_reporting.sql
let
    Source     = LoadTable("raw_wh_reporting"),
    Typed      = Table.TransformColumnTypes(Source, {
                     {"emt_supplier2", type text},
                     {"wh_re",         type text}
                 }),
    Normalized = Table.TransformColumns(Typed, {
                     {"emt_supplier2", each Text.Upper(Text.Trim(_)), type text},
                     {"wh_re",         each Text.Trim(_),             type text}
                 }),
    NotEmpty   = Table.SelectRows(Normalized, each [emt_supplier2] <> null and [emt_supplier2] <> ""),
    Deduped    = Table.Distinct(NotEmpty, {"emt_supplier2"}),
    Final      = Table.SelectColumns(Deduped, {"emt_supplier2", "wh_re"})
in
    Final
