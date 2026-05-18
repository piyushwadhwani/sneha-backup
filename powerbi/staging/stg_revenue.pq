// staging/stg_revenue
// Source: raw_revenue (data/exports/raw_revenue.csv, exported from
// data/warehouse.duckdb).  Already domain-concatenated and snake_cased.
//
// 1. Type-cast all 50+ columns to their expected types (text/integer/double).
// 2. FX normalization (workbook 2026):
//      - USD rows missing exch_rates -> default to 1.0
//      - Compute ext_inv_val / so_price / cost / ext_gm in USD using
//        original-currency * exch_rates, falling back to QAD-provided USD.
// 3. Anti-join against map_bill_to_exclude (both wildcard '' domain and
//    explicit per-domain rows).
//
// SQL: src/sqlmesh_project/models/staging/stg_revenue.sql

let
    Source = LoadTable("raw_revenue"),

    // ----- 1. Type-cast + trim/null-empty for every text column ------------
    Typed = Table.TransformColumnTypes(Source, {
        {"report_period",                  type text},
        {"inv_yyyymm",                     Int64.Type},
        {"inv_date",                       type text},
        {"ord_yyyymm",                     type text},
        {"ord_date",                       type text},
        {"endcust",                        type text},
        {"bill_to",                        type text},
        {"customer_name",                  type text},
        {"cust_type",                      type text},
        {"order_line",                     type text},
        {"sales_order",                    type text},
        {"line",                           type text},
        {"customer_po",                    type text},
        {"ord_type",                       type text},
        {"invoice_number",                 type text},
        {"pc",                             type text},
        {"pg",                             type text},
        {"item_group",                     type text},
        {"item_number",                    type text},
        {"pn_nohyphen",                    type text},
        {"customer_item",                  type text},
        {"qty_invoiced",                   type number},
        {"ext_inv_val_usd",                type number},
        {"shipto",                         type text},
        {"shiptocust",                     type text},
        {"shipto_country",                 type text},
        {"shipto_city",                    type text},
        {"price_usd",                      type number},
        {"std_cost_usd",                   type number},
        {"ext_gm_usd",                     type number},
        {"ext_inv_val_originalcurrency",   type number},
        {"price_originalcurrency",         type number},
        {"std_cost_originalcurrency",      type number},
        {"ext_gm_originalcurrency",        type number},
        {"description",                    type text},
        {"site",                           type text},
        {"emt_supplier",                   type text},
        {"emt_supplier2",                  type text},
        {"emt_type",                       type text},
        {"user_id",                        type text},
        {"item_added",                     type text},
        {"design_group",                   type text},
        {"remarks",                        type text},
        {"exch_rates",                     type number},
        {"domain",                         type text},
        {"currency_original",              type text}
    }),

    // Filter: inv_yyyymm must cast cleanly (already integer-typed; null-filter)
    HasInvYyyymm = Table.SelectRows(Typed, each [inv_yyyymm] <> null),

    // NULLIF(TRIM(x), '') for every text column we keep.  Helper:
    NullIfBlank = (v) => if v = null then null else (let t = Text.Trim(v) in if t = "" then null else t),

    Cleaned = Table.TransformColumns(HasInvYyyymm, {
        {"inv_date",           NullIfBlank, type text},
        {"ord_yyyymm",         NullIfBlank, type text},
        {"ord_date",           NullIfBlank, type text},
        {"endcust",            NullIfBlank, type text},
        {"bill_to",            NullIfBlank, type text},
        {"customer_name",      NullIfBlank, type text},
        {"cust_type",          NullIfBlank, type text},
        {"order_line",         NullIfBlank, type text},
        {"sales_order",        NullIfBlank, type text},
        {"line",               NullIfBlank, type text},
        {"customer_po",        NullIfBlank, type text},
        {"ord_type",           NullIfBlank, type text},
        {"invoice_number",     NullIfBlank, type text},
        {"pc",                 NullIfBlank, type text},
        {"pg",                 NullIfBlank, type text},
        {"item_group",         NullIfBlank, type text},
        {"item_number",        NullIfBlank, type text},
        {"pn_nohyphen",        NullIfBlank, type text},
        {"customer_item",      NullIfBlank, type text},
        {"shipto",             NullIfBlank, type text},
        {"shiptocust",         NullIfBlank, type text},
        {"shipto_country",     NullIfBlank, type text},
        {"shipto_city",        NullIfBlank, type text},
        {"description",        NullIfBlank, type text},
        {"site",               NullIfBlank, type text},
        {"emt_supplier",       NullIfBlank, type text},
        {"emt_supplier2",      NullIfBlank, type text},
        {"emt_type",           NullIfBlank, type text},
        {"user_id",            NullIfBlank, type text},
        {"item_added",         NullIfBlank, type text},
        {"design_group",       NullIfBlank, type text},
        {"remarks",            NullIfBlank, type text},
        {"domain",             NullIfBlank, type text},
        {"currency_original",  NullIfBlank, type text}
    }),

    // ----- 2. Rename columns to the SQLMesh output names -------------------
    Renamed = Table.RenameColumns(Cleaned, {
        {"endcust",                        "end_cust"},
        {"pn_nohyphen",                    "pn_no_hyphen"},
        {"ext_inv_val_usd",                "ext_inv_val_qad_usd"},
        {"shipto",                         "ship_to"},
        {"shiptocust",                     "ship_to_cust"},
        {"shipto_country",                 "ship_to_country"},
        {"shipto_city",                    "ship_to_city"},
        {"price_usd",                      "so_price_qad_usd"},
        {"std_cost_usd",                   "cost_qad_usd"},
        {"ext_gm_usd",                     "ext_gm_qad_usd"},
        {"ext_inv_val_originalcurrency",   "ext_inv_val_original_currency"},
        {"price_originalcurrency",         "price_original_currency"},
        {"std_cost_originalcurrency",      "std_cost_original_currency"},
        {"ext_gm_originalcurrency",        "ext_gm_original_currency"},
        {"exch_rates",                     "exch_rates_raw"}
    }),

    // ----- 3. FX normalization --------------------------------------------
    WithFx = Table.AddColumn(Renamed, "exch_rates",
        each
            if Text.Upper(if [currency_original] = null then "" else [currency_original]) = "USD"
               and ([exch_rates_raw] = null or [exch_rates_raw] = 0)
            then 1.0
            else [exch_rates_raw],
        type number
    ),

    // ----- 4. Compute USD measures with COALESCE fallback ------------------
    Coalesce2 = (a, b) => if a <> null then a else b,
    CalcFx = (orig, rate) =>
        if orig <> null and rate <> null then orig * rate else null,

    WithExtInvVal = Table.AddColumn(WithFx, "ext_inv_val",
        each Coalesce2(CalcFx([ext_inv_val_original_currency], [exch_rates]), [ext_inv_val_qad_usd]),
        type number),
    WithSoPrice = Table.AddColumn(WithExtInvVal, "so_price",
        each Coalesce2(CalcFx([price_original_currency], [exch_rates]), [so_price_qad_usd]),
        type number),
    WithCost = Table.AddColumn(WithSoPrice, "cost",
        each Coalesce2(CalcFx([std_cost_original_currency], [exch_rates]), [cost_qad_usd]),
        type number),
    WithExtGm = Table.AddColumn(WithCost, "ext_gm",
        each Coalesce2(CalcFx([ext_gm_original_currency], [exch_rates]), [ext_gm_qad_usd]),
        type number),

    // ----- 5. Drop the raw/QAD-side columns (matches `EXCLUDE` in SQL) -----
    DropRaw = Table.RemoveColumns(WithExtGm, {
        "exch_rates_raw",
        "ext_inv_val_qad_usd", "so_price_qad_usd", "cost_qad_usd", "ext_gm_qad_usd"
    }),

    // ----- 6. Anti-join against map_bill_to_exclude ------------------------
    // SQL semantics:
    //   NOT EXISTS (SELECT 1 FROM map_bill_to_exclude excl
    //     WHERE excl.bill_to_exclude = UPPER(TRIM(COALESCE(bill_to,'')))
    //       AND (excl.domain = '' OR excl.domain = UPPER(TRIM(COALESCE(domain,'')))))
    Excl = map_bill_to_exclude,

    // Build a set of (domain, bill_to) keys to exclude.  We expand wildcard
    // rows (domain = '') in code rather than during the join.
    ExclWildcard = Table.SelectRows(Excl, each [domain] = ""),
    ExclScoped   = Table.SelectRows(Excl, each [domain] <> ""),

    WildcardSet = List.Buffer(List.Distinct(ExclWildcard[bill_to_exclude])),
    ScopedKeys  = List.Buffer(
        List.Distinct(
            Table.AddColumn(ExclScoped, "_key", each [domain] & "|" & [bill_to_exclude])[_key]
        )
    ),

    NormBT  = (v) => if v = null then "" else Text.Upper(Text.Trim(v)),
    NormDom = (v) => if v = null then "" else Text.Upper(Text.Trim(v)),

    Filtered = Table.SelectRows(DropRaw, each
        not List.Contains(WildcardSet, NormBT([bill_to]))
        and not List.Contains(ScopedKeys, NormDom([domain]) & "|" & NormBT([bill_to]))
    )
in
    Filtered
