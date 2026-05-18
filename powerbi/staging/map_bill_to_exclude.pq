// staging/map_bill_to_exclude
// Source: dim_billto_exclude (SCD-2 dim maintained by src/load.py).
// Bill-to codes excluded from revenue reporting, optionally domain-scoped.
// Filters dim rows valid in ReportPeriod (@period >= valid_from AND
// (valid_to IS NULL OR @period <= valid_to)).
//
// SQL: src/sqlmesh_project/models/staging/map_bill_to_exclude.sql
let
    Source     = LoadTable("dim_billto_exclude"),

    Typed      = Table.TransformColumnTypes(Source, {
                     {"domain",            type text},
                     {"bill_to_exclude",   type text},
                     {"valid_from_period", type text},
                     {"valid_to_period",   type text}
                 }),

    // @period >= valid_from AND (valid_to IS NULL OR @period <= valid_to)
    PeriodFiltered = Table.SelectRows(Typed, each
        ReportPeriod >= [valid_from_period]
        and ([valid_to_period] = null or ReportPeriod <= [valid_to_period])
    ),

    // Normalize: domain may be null/blank -> empty string; bill_to_exclude must not be empty
    WithKeys = Table.AddColumn(
        Table.AddColumn(
            PeriodFiltered,
            "_domain_norm",
            each let d = [domain] in if d = null then "" else Text.Upper(Text.Trim(d)),
            type text
        ),
        "_bte_norm",
        each let v = [bill_to_exclude] in if v = null then "" else Text.Upper(Text.Trim(v)),
        type text
    ),

    NotEmpty = Table.SelectRows(WithKeys, each [_bte_norm] <> ""),

    Renamed = Table.RenameColumns(NotEmpty, {{"_domain_norm", "domain"}, {"_bte_norm", "bill_to_exclude"}}),
    Selected = Table.SelectColumns(Renamed, {"domain", "bill_to_exclude"}),
    Distincted = Table.Distinct(Selected)
in
    Distincted
