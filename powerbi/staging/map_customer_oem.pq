// staging/map_customer_oem
// Source: raw_customer_oem (mappings/current/customer_oem_lookup.xlsx).
// End-customer key -> OEM_RE reporting label.  Dedupes on end_cust_key.
//
// SQL: src/sqlmesh_project/models/staging/map_customer_oem.sql
let
    Source     = LoadTable("raw_customer_oem"),
    Typed      = Table.TransformColumnTypes(Source, {
                     {"end_cust_key", type text},
                     {"oem_re",       type text}
                 }),
    Normalized = Table.TransformColumns(Typed, {
                     {"end_cust_key", each Text.Upper(Text.Trim(_)), type text},
                     {"oem_re",       each Text.Trim(_),             type text}
                 }),
    NotEmpty   = Table.SelectRows(Normalized, each [end_cust_key] <> null and [end_cust_key] <> ""),
    Deduped    = Table.Distinct(NotEmpty, {"end_cust_key"}),
    Final      = Table.SelectColumns(Deduped, {"end_cust_key", "oem_re"})
in
    Final
