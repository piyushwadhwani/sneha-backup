// staging/map_item_cost_fx_rates
// Source: raw_item_cost_fx_rates (mappings/current/map_item_cost_fx_rates.csv).
// Item-cost FX rates by source domain (local currency -> USD).  DEFAULT row
// provides the fallback for unmapped domains.
//
// SQL: src/sqlmesh_project/models/staging/map_item_cost_fx_rates.sql
let
    Source        = LoadTable("raw_item_cost_fx_rates"),
    Typed         = Table.TransformColumnTypes(Source, {
                        {"domain",            type text},
                        {"item_cost_fx_rate", type number},
                        {"currency_note",     type text}
                    }),
    Normalized    = Table.TransformColumns(Typed, {
                        {"domain",        each Text.Upper(Text.Trim(_)), type text},
                        {"currency_note", each Text.Trim(_),             type text}
                    }),
    NotEmpty      = Table.SelectRows(Normalized, each [domain] <> null and [domain] <> ""),
    Deduped       = Table.Distinct(NotEmpty, {"domain"}),
    Final         = Table.SelectColumns(Deduped, {"domain", "item_cost_fx_rate", "currency_note"})
in
    Final
