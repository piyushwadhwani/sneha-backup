// staging/map_billto_customer
// Source: raw_billto_customer (mappings/current/billto_customer_lookup.xlsx).
// Bill-to key -> billto_cust_name_re reporting label.  Dedupes on bill_to_key.
//
// SQL: src/sqlmesh_project/models/staging/map_billto_customer.sql
let
    Source     = LoadTable("raw_billto_customer"),
    Typed      = Table.TransformColumnTypes(Source, {
                     {"bill_to_key",          type text},
                     {"billto_cust_name_re",  type text}
                 }),
    Normalized = Table.TransformColumns(Typed, {
                     {"bill_to_key",         each Text.Upper(Text.Trim(_)), type text},
                     {"billto_cust_name_re", each Text.Trim(_),             type text}
                 }),
    NotEmpty   = Table.SelectRows(Normalized, each [bill_to_key] <> null and [bill_to_key] <> ""),
    Deduped    = Table.Distinct(NotEmpty, {"bill_to_key"}),
    Final      = Table.SelectColumns(Deduped, {"bill_to_key", "billto_cust_name_re"})
in
    Final
