// staging/stg_item_cost
// Source: raw_item_cost (data/exports/raw_item_cost.csv).
// Joins per-domain FX rates and computes USD unit costs using SQL DB 2026
// workbook formulas (see SQL header for details).
//
// Two rank columns drive the mart join strategy:
//   item_cost_rank        - best row per (domain, site, item_number)
//   item_cost_domain_rank - best row per (domain, item_number) fallback
//
// SQL: src/sqlmesh_project/models/staging/stg_item_cost.sql

let
    Source = LoadTable("raw_item_cost"),

    // ----- 1. Domain detection: source_domain, fallback to source_file ----
    Typed = Table.TransformColumnTypes(Source, {
        {"source_domain",   type text},
        {"source_file",     type text},
        {"site",            type text},
        {"item",            type text},
        {"cost_set",        type text},
        {"cost_set_type",   type text},
        {"cost_total",      type number},
        {"cost_update",     type text},
        {"material_tl",     type number},
        {"labor_tl",        type number},
        {"burden_tl",       type number},
        {"overhead_tl",     type number},
        {"subcontract_tl",  type number},
        {"material_ll",     type number},
        {"labor_ll",        type number},
        {"burden_ll",       type number},
        {"overhead_ll",     type number},
        {"subcontract_ll",  type number},
        {"source_key",      type text}
    }),

    NullIfBlank = (v) => if v = null then null else (let t = Text.Trim(v) in if t = "" then null else t),

    DomainFromFile = (sf) =>
        let u = if sf = null then "" else Text.Upper(sf) in
        if Text.Contains(u, "HSIOCHN")  then "HSIOCHN"
        else if Text.Contains(u, "HSIOCFC")  then "HSIOCFC"
        else if Text.Contains(u, "HSIOIN")   then "HSIOIN"
        else if Text.Contains(u, "HSIOVTNM") then "HSIOVTNM"
        else "",

    WithDomain = Table.AddColumn(Typed, "domain",
        each let s = NullIfBlank([source_domain]) in
            Text.Upper(Text.Trim(if s <> null then s else DomainFromFile([source_file]))),
        type text),

    // ----- 2. Drop rows with empty item -----------------------------------
    WithItem = Table.AddColumn(WithDomain, "item_number_norm",
        each let v = NullIfBlank([item]) in if v = null then null else Text.Upper(v),
        type text),
    ItemNotNull = Table.SelectRows(WithItem, each [item_number_norm] <> null),

    // ----- 3. Local-currency component sums (subcontract is part of DM) ---
    SafeNum = (x) => if x = null then 0.0 else x,

    Components = Table.AddColumn(
        Table.AddColumn(
            Table.AddColumn(ItemNotNull, "site_norm",
                each let v = [site] in if v = null then null else Text.Upper(Text.Trim(v)), type text),
            "cost_set_clean",
            each if [cost_set] = null then "" else Text.Trim([cost_set]), type text),
        "cost_set_type_clean",
        each if [cost_set_type] = null then "" else Text.Trim([cost_set_type]), type text),

    LocalSums = Table.AddColumn(
        Table.AddColumn(
            Table.AddColumn(Components, "dm_local",
                each SafeNum([material_tl]) + SafeNum([material_ll])
                   + SafeNum([subcontract_tl]) + SafeNum([subcontract_ll]),
                type number),
            "dl_local",
            each SafeNum([labor_tl]) + SafeNum([labor_ll]),
            type number),
        "burden_local",
        each SafeNum([burden_tl]) + SafeNum([overhead_tl])
           + SafeNum([burden_ll]) + SafeNum([overhead_ll]),
        type number),

    // ----- 4. Join FX rates (and resolve DEFAULT fallback) ----------------
    FxAll       = map_item_cost_fx_rates,
    FxKnown     = Table.SelectRows(FxAll, each [domain] <> "DEFAULT"),
    DefaultFxList = Table.SelectRows(FxAll, each [domain] = "DEFAULT")[item_cost_fx_rate],
    DefaultFx   = if List.Count(DefaultFxList) > 0 then DefaultFxList{0} else 1.0,

    FxJoined = Table.NestedJoin(LocalSums, {"domain"}, FxKnown, {"domain"}, "_fx", JoinKind.LeftOuter),
    FxExpanded = Table.ExpandTableColumn(FxJoined, "_fx", {"item_cost_fx_rate"}, {"_fx_rate"}),

    WithFx = Table.AddColumn(
        Table.AddColumn(FxExpanded, "item_cost_fx_rate",
            each if [_fx_rate] <> null then [_fx_rate] else DefaultFx,
            type number),
        "item_cost_fx_rate_status",
        each if [_fx_rate] <> null then "KNOWN_DOMAIN_FX" else "DEFAULT_FX_RATE",
        type text),

    // ----- 5. TOR factor + landing % per domain (workbook 2026) ----------
    TorFactor = (d) =>
        if d = "HSIOCHN"  then 1.15
        else if d = "HSIOCFC"  then 1.15
        else if d = "HSIOIN"   then 1.0 / 0.90
        else if d = "HSIOVTNM" then 1.08
        else 1.0,

    LandingPct = (d) =>
        if d = "HSIOCHN"  then 0.0041
        else if d = "HSIOCFC"  then 0.0041
        else if d = "HSIOIN"   then 0.0041
        else if d = "HSIOVTNM" then 0.008
        else 0.0,

    WithTorLanding =
        Table.AddColumn(
            Table.AddColumn(WithFx, "tor_factor",  each TorFactor([domain]),  type number),
            "landing_pct", each LandingPct([domain]), type number),

    // ----- 6. USD components and TOR math ---------------------------------
    UsdComponents =
        Table.AddColumn(
            Table.AddColumn(
                Table.AddColumn(WithTorLanding, "dm_usd_unit",
                    each [dm_local] * [item_cost_fx_rate], type number),
                "dl_usd_unit",  each [dl_local]  * [item_cost_fx_rate], type number),
            "burden_usd_unit", each [burden_local] * [item_cost_fx_rate], type number),

    Tor =
        Table.AddColumn(
            Table.AddColumn(
                Table.AddColumn(
                    Table.AddColumn(UsdComponents, "cost_total_usd_unit",
                        each [dm_usd_unit] + [dl_usd_unit] + [burden_usd_unit], type number),
                    "tor_dm_usd_unit",     each [dm_usd_unit]     * [tor_factor], type number),
                "tor_dl_usd_unit",         each [dl_usd_unit]     * [tor_factor], type number),
            "tor_burden_usd_unit",         each [burden_usd_unit] * [tor_factor], type number),

    TorRounded = Table.AddColumn(Tor, "tor_material_usd_unit",
        each Number.Round([tor_dm_usd_unit] + [tor_dl_usd_unit] + [tor_burden_usd_unit], 5),
        type number),

    WithLanding =
        Table.AddColumn(
            Table.AddColumn(TorRounded, "landing_usd_unit",
                each Number.Round([tor_material_usd_unit] * [landing_pct], 5), type number),
            "tor_total_usd_unit",
            each [tor_material_usd_unit] + Number.Round([tor_material_usd_unit] * [landing_pct], 5),
            type number),

    // ----- 7. Two ROW_NUMBER ranks (preserve SQL ORDER BY semantics) ------
    // Rank order:
    //   1. cost_set = 'standard'    (preferred)
    //   2. cost_set_type = 'gl'     (preferred)
    //   3. cost_update DESC NULLS LAST   (most recent first)
    //   4. source_key ASC                (tiebreak)
    AddSortKeys = Table.AddColumn(
        Table.AddColumn(
            Table.AddColumn(
                Table.AddColumn(WithLanding, "_k_cost_set",
                    each if Text.Lower([cost_set_clean]) = "standard" then 0 else 1,
                    Int64.Type),
                "_k_cost_type",
                each if Text.Lower([cost_set_type_clean]) = "gl" then 0 else 1,
                Int64.Type),
            "_k_cost_update",
            // Try to parse as date for proper DESC ordering; null sorts last.
            // We invert via negative ticks so a single ASC sort works.
            each try Date.From([cost_update]) otherwise null,
            type nullable date),
        "_k_source_key",
        each if [source_key] = null then "" else [source_key],
        type text),

    // M's Order.Descending puts nulls first; emulate "NULLS LAST" via a flag column.
    SortedExact2 = Table.Sort(
        Table.AddColumn(AddSortKeys, "_null_update", each [_k_cost_update] = null, type logical),
        {
            {"domain",            Order.Ascending},
            {"site_norm",         Order.Ascending},
            {"item_number_norm",  Order.Ascending},
            {"_k_cost_set",       Order.Ascending},
            {"_k_cost_type",      Order.Ascending},
            {"_null_update",      Order.Ascending},  // false (0) before true (1) -> nulls last
            {"_k_cost_update",    Order.Descending},
            {"_k_source_key",     Order.Ascending}
        }
    ),

    // Add row_number per (domain, site_norm, item_number_norm)
    AddExactRank = Table.Group(
        SortedExact2,
        {"domain", "site_norm", "item_number_norm"},
        {{"_grp", each Table.AddIndexColumn(_, "item_cost_rank", 1, 1, Int64.Type), type table}}
    ),
    UnnestExact = Table.Combine(AddExactRank[_grp]),

    // Second rank by (domain, item_number_norm)
    SortedDomain = Table.Sort(
        Table.AddColumn(UnnestExact, "_null_update2", each [_k_cost_update] = null, type logical),
        {
            {"domain",            Order.Ascending},
            {"item_number_norm",  Order.Ascending},
            {"_k_cost_set",       Order.Ascending},
            {"_k_cost_type",      Order.Ascending},
            {"_null_update2",     Order.Ascending},
            {"_k_cost_update",    Order.Descending},
            {"_k_source_key",     Order.Ascending}
        }
    ),
    AddDomainRank = Table.Group(
        SortedDomain,
        {"domain", "item_number_norm"},
        {{"_grp", each Table.AddIndexColumn(_, "item_cost_domain_rank", 1, 1, Int64.Type), type table}}
    ),
    UnnestDomain = Table.Combine(AddDomainRank[_grp]),

    // ----- 8. Final column projection (matches SQL output) ---------------
    Final = Table.SelectColumns(
        Table.RenameColumns(UnnestDomain, {
            {"site_norm",            "site"},
            {"item_number_norm",     "item_number"},
            {"cost_set_clean",       "cost_set"},
            {"cost_set_type_clean",  "cost_set_type"},
            {"cost_total",           "cost_total_local"},
            {"material_tl",          "material_tl_local"},
            {"labor_tl",             "labor_tl_local"},
            {"burden_tl",            "burden_tl_local"},
            {"overhead_tl",          "overhead_tl_local"},
            {"subcontract_tl",       "subcontract_tl_local"},
            {"material_ll",          "material_ll_local"},
            {"labor_ll",             "labor_ll_local"},
            {"burden_ll",            "burden_ll_local"},
            {"overhead_ll",          "overhead_ll_local"},
            {"subcontract_ll",       "subcontract_ll_local"}
        }),
        {
            "domain", "site", "item_number",
            "cost_set", "cost_set_type",
            "cost_total_local",
            "material_tl_local", "labor_tl_local", "burden_tl_local",
            "overhead_tl_local", "subcontract_tl_local",
            "material_ll_local", "labor_ll_local", "burden_ll_local",
            "overhead_ll_local", "subcontract_ll_local",
            "item_cost_fx_rate", "item_cost_fx_rate_status",
            "tor_factor", "landing_pct",
            "dm_usd_unit", "dl_usd_unit", "burden_usd_unit",
            "cost_total_usd_unit",
            "tor_dm_usd_unit", "tor_dl_usd_unit", "tor_burden_usd_unit",
            "tor_material_usd_unit", "landing_usd_unit", "tor_total_usd_unit",
            "item_cost_rank", "item_cost_domain_rank",
            "source_key"
        }
    )
in
    Final
