// _helpers/Parameters.pq
//
// Power BI / Dataflow Gen 2 parameter definitions.
// Create each of these as a named parameter (Home -> Manage Parameters -> New)
// before importing the query files.  M does not have a single "parameters file"
// in the same sense as dbt vars; each parameter below is a separate named query.
//
// ----------------------------------------------------------------------------
// 1. SourceMode      : "csv" | "lakehouse"
//      Controls whether LoadTable reads from local files or a Fabric Lakehouse.
//
// 2. ReportPeriod    : text, format "YYYY-MM"  (e.g. "2026-04")
//      Equivalent to the SQLMesh @period macro.  Used by map_bill_to_exclude,
//      map_item_cost, map_item_group to filter SCD-2 dim rows valid at @period.
//
// 3. LocalDataRoot   : text, absolute path
//      Used when SourceMode = "csv".  Should point at the repo root that
//      contains data/ and mappings/.  Example:
//        "C:\Users\snehac\OneDrive - Amphenol HSIO\Documents\python\reporting-automation-copilot"
//
// 4. LakehouseWorkspace : text  (Fabric workspace ID or name)
// 5. LakehouseName      : text  (Lakehouse artifact name)
//      Both used only when SourceMode = "lakehouse".
//
// ----------------------------------------------------------------------------
// Reference values (paste each as a separate parameter):

[
    SourceMode          = "csv",                                                      // change to "lakehouse" for Fabric
    ReportPeriod        = "2026-04",                                                  // YYYY-MM
    LocalDataRoot       = "C:\Users\snehac\OneDrive - Amphenol HSIO\Documents\python\reporting-automation-copilot",
    LakehouseWorkspace  = "<your-workspace-id-or-name>",
    LakehouseName       = "<your-lakehouse-name>"
]
