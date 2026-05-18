// staging/map_country_reporting
// Source: raw_country (mappings/current/country_lookup.xlsx).
// Ship-to country -> country_re reporting label.  Dedupes on ship_to_country_key.
//
// SQL: src/sqlmesh_project/models/staging/map_country_reporting.sql
let
    Source     = LoadTable("raw_country"),
    Typed      = Table.TransformColumnTypes(Source, {
                     {"ship_to_country_key", type text},
                     {"country_re",          type text}
                 }),
    Normalized = Table.TransformColumns(Typed, {
                     {"ship_to_country_key", each Text.Upper(Text.Trim(_)), type text},
                     {"country_re",          each Text.Trim(_),             type text}
                 }),
    NotEmpty   = Table.SelectRows(Normalized, each [ship_to_country_key] <> null and [ship_to_country_key] <> ""),
    Deduped    = Table.Distinct(NotEmpty, {"ship_to_country_key"}),
    Final      = Table.SelectColumns(Deduped, {"ship_to_country_key", "country_re"})
in
    Final
