// staging/map_cost_multiplier
// Source: raw_wh_cost_mult (mappings/current/wh_cost_multiplier.xlsx).
// Cost multiplier per EMT_SUPPLIER2 for Consol SM$ formula.  Dedupes on
// emt_supplier2.  Contains DEFAULT row as fallback for unmapped warehouses.
//
// SQL: src/sqlmesh_project/models/staging/map_cost_multiplier.sql
let
    Source     = LoadTable("raw_wh_cost_mult"),
    Typed      = Table.TransformColumnTypes(Source, {
                     {"emt_supplier2", type text},
                     {"multiplier",    type number}
                 }),
    Normalized = Table.TransformColumns(Typed, {
                     {"emt_supplier2", each Text.Upper(Text.Trim(_)), type text}
                 }),
    NotEmpty   = Table.SelectRows(Normalized, each [emt_supplier2] <> null and [emt_supplier2] <> ""),
    Deduped    = Table.Distinct(NotEmpty, {"emt_supplier2"}),
    Final      = Table.SelectColumns(Deduped, {"emt_supplier2", "multiplier"})
in
    Final
