// staging/stg_misship_ledger
// Source: fact_misship_ledger (cross-period table, all rows surfaced regardless
// of ReportPeriod - misship deferrals shift invoices both forward and back).
// Normalises business keys for the fact_revenue_adjusted join.
//
// SQL: src/sqlmesh_project/models/staging/stg_misship_ledger.sql
let
    Source = LoadTable("fact_misship_ledger"),

    Typed = Table.TransformColumnTypes(Source, {
                {"invoice_number",     type text},
                {"domain",             type text},
                {"origin_period",      type text},
                {"deferred_to_period", type text}
            }),

    // NULLIF(UPPER(TRIM(domain)), '') -> null if blank
    WithKeys = Table.AddColumn(
        Table.AddColumn(
            Typed,
            "invoice_number_norm",
            each let v = [invoice_number] in if v = null then null else Text.Upper(Text.Trim(v)),
            type text
        ),
        "domain_norm",
        each let v = [domain] in
            if v = null then null
            else let t = Text.Upper(Text.Trim(v)) in if t = "" then null else t,
        type text
    ),

    Filtered = Table.SelectRows(WithKeys, each
        [invoice_number_norm] <> null and [invoice_number_norm] <> ""
        and [origin_period]      <> null
        and [deferred_to_period] <> null
    ),

    Selected = Table.SelectColumns(Filtered,
        {"invoice_number_norm", "domain_norm", "origin_period", "deferred_to_period"}
    ),

    Renamed = Table.RenameColumns(Selected, {
        {"invoice_number_norm", "invoice_number"},
        {"domain_norm",         "domain"}
    })
in
    Renamed
