// _helpers/LoadTable.pq
//
// Single source-abstraction function used by every model in this folder.
// Resolves a logical table name (e.g. "raw_revenue", "dim_item_cost",
// "map_item_cost_fx_rates") to a Power Query table, sourced according to the
// SourceMode parameter.
//
// Usage in a model:
//     let
//         Source = LoadTable("raw_customer_oem"),
//         ...
//     in
//         ...
//
// SourceMode = "csv":
//   - raw_revenue / raw_backlog / raw_gl / raw_item_cost / raw_item_cost_fx_rates
//     -> read from data/warehouse parquet exports (one per logical table) OR
//        from the CSV/XLSX mappings folder.  Adjust the path map below to
//        match your local export layout.
//   - dim_*  -> read parquet/CSV exports of the DuckDB dim_* tables.
//
// SourceMode = "lakehouse":
//   - Uses Lakehouse.Contents to navigate to the Tables area of the named
//     Lakehouse, returning the matching managed table.

let
    LoadTable = (tableName as text) as table =>
    let
        // --------------------------------------------------------------------
        // CSV / local-file source paths.  Edit the right-hand side of each
        // entry below to match where you export the warehouse tables to.
        // Defaults assume `data/exports/<table>.csv` for raw/dim tables and
        // `mappings/current/<file>` for the reference lookups that ship as
        // Excel/CSV in the repo.
        // --------------------------------------------------------------------
        FolderRoot = LocalDataRoot,
        ExportsDir = FolderRoot & "\data\exports",
        MappingsDir = FolderRoot & "\mappings\current",

        // Logical table -> (kind, path).  kind in {"csv", "xlsx-sheet1"}.
        CsvPathMap = [
            // Per-period raw inputs (exported from data/warehouse.duckdb)
            raw_revenue                = [kind = "csv", path = ExportsDir & "\raw_revenue.csv"],
            raw_backlog                = [kind = "csv", path = ExportsDir & "\raw_backlog.csv"],
            raw_gl                     = [kind = "csv", path = ExportsDir & "\raw_gl.csv"],
            raw_item_cost              = [kind = "csv", path = ExportsDir & "\raw_item_cost.csv"],

            // Non-SCD reference lookups (mappings/current/*.xlsx + the FX CSV)
            raw_customer_oem           = [kind = "xlsx-sheet1", path = MappingsDir & "\customer_oem_lookup.xlsx"],
            raw_billto_customer        = [kind = "xlsx-sheet1", path = MappingsDir & "\billto_customer_lookup.xlsx"],
            raw_country                = [kind = "xlsx-sheet1", path = MappingsDir & "\country_lookup.xlsx"],
            raw_wh_cost_mult           = [kind = "xlsx-sheet1", path = MappingsDir & "\wh_cost_multiplier.xlsx"],
            raw_wh_reporting           = [kind = "xlsx-sheet1", path = MappingsDir & "\wh_reporting_lookup.xlsx"],
            raw_item_cost_fx_rates     = [kind = "csv", path = MappingsDir & "\map_item_cost_fx_rates.csv"],

            // SCD-2 dims managed by src/load.py (exported from warehouse.duckdb)
            dim_item_cost              = [kind = "csv", path = ExportsDir & "\dim_item_cost.csv"],
            dim_item_group_mapping     = [kind = "csv", path = ExportsDir & "\dim_item_group_mapping.csv"],
            dim_billto_exclude         = [kind = "csv", path = ExportsDir & "\dim_billto_exclude.csv"],
            dim_cust_type_mapping      = [kind = "csv", path = ExportsDir & "\dim_cust_type_mapping.csv"],

            // Misship ledger (cross-period, managed by src/load.py)
            fact_misship_ledger        = [kind = "csv", path = ExportsDir & "\fact_misship_ledger.csv"]
        ],

        // --------------------------------------------------------------------
        // CSV reader
        // --------------------------------------------------------------------
        ReadCsv = (p as text) as table =>
            let
                Raw = Csv.Document(
                    File.Contents(p),
                    [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]
                ),
                Header = Table.PromoteHeaders(Raw, [PromoteAllScalars = true])
            in
                Header,

        // --------------------------------------------------------------------
        // XLSX reader - first sheet, headers in row 1
        // --------------------------------------------------------------------
        ReadXlsx = (p as text) as table =>
            let
                Book = Excel.Workbook(File.Contents(p), null, true),
                FirstSheet = Book{0}[Data],
                Header = Table.PromoteHeaders(FirstSheet, [PromoteAllScalars = true])
            in
                Header,

        // --------------------------------------------------------------------
        // Lakehouse reader (Fabric only)
        // --------------------------------------------------------------------
        ReadLakehouse = (name as text) as table =>
            let
                Workspaces = Fabric.Workspaces(),
                WS = Table.SelectRows(
                    Workspaces,
                    each [workspaceId] = LakehouseWorkspace or [workspaceName] = LakehouseWorkspace
                ){0}[Data],
                LH = Table.SelectRows(WS, each [lakehouseName] = LakehouseName){0}[Data],
                Tables = LH{[Id = "Tables"]}[Data],
                Tbl = Table.SelectRows(Tables, each [Name] = name){0}[Data]
            in
                Tbl,

        // --------------------------------------------------------------------
        // Dispatch
        // --------------------------------------------------------------------
        result =
            if SourceMode = "lakehouse" then
                ReadLakehouse(tableName)
            else
                let
                    entry = Record.Field(CsvPathMap, tableName)
                in
                    if entry[kind] = "csv" then ReadCsv(entry[path])
                    else if entry[kind] = "xlsx-sheet1" then ReadXlsx(entry[path])
                    else error "LoadTable: unknown kind for " & tableName
    in
        result,

    // Type signature
    LoadTableTyped = Value.ReplaceType(
        LoadTable,
        type function (tableName as text) as table
    )
in
    LoadTableTyped
