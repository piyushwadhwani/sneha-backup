# SQLMesh + Dagster + Polars Integration Recommendations

## Executive Summary

Your reporting automation pipeline is well-structured but ready to scale beyond manual orchestration. Here's where each tool adds value:

- **SQLMesh**: Replace the DuckDB SQL scripts with versioned, testable SQL data models
- **Dagster**: Add scheduling, monitoring, error recovery, and multi-environment support
- **Polars**: Optimize mapping joins and complex transformations (cost-benefit: medium)

---

## Part 1: Current Pipeline Analysis

### What's Working Well
- ✅ Modular Python scripts (promote → validate → transform → export → report)
- ✅ Config-driven (settings.xlsx with schema registry)
- ✅ Version-aware output folders (v1, v2, vN support)
- ✅ YTD cumulative table logic
- ✅ Data lineage via manifest.json

### Pain Points & Gaps

#### 1. **Transform Layer (src/transform.py)** — MOST CRITICAL
**Problem**: 300+ lines of hardcoded DuckDB SQL with:
- Manual column sanitization (regex renaming)
- Complex multi-stage joins (raw → staged → curated)
- Business logic mixed with SQL (FX rates, hierarchies)
- No SQL versioning or testing
- Changes require full script edits + validation

**Current Flow**:
```
raw_revenue.xlsx → sanitize columns → join customer_mapping 
                 → enriched staging → curated_revenue table 
                 → export to Parquet → report generation
```

**Issue**: Hard to track what transformations changed month-to-month, impossible to A/B test new mapping logic.

#### 2. **Validation Layer (src/validate.py)**
**Problem**: Schema checks only; no:
- Data quality metrics (duplicates, outliers)
- Referential integrity monitoring
- Reconciliation against prior months
- Custom business rule enforcement

#### 3. **Download Orchestration**
**Problem**: Manual trigger via CLI menu; no:
- Retry logic or partial recovery
- Multi-source scheduling
- Error notifications
- Dependency management (validate files before transform)

#### 4. **Anonymization Module**
**Problem**: Separate from main pipeline; relies on Pandas instead of vectorized approach. No scheduling or error handling.

#### 5. **Operations**
**Problem**: 
- No data lineage UI or troubleshooting tools
- Logs are JSON files; hard to query
- No alerting on failures
- No way to re-run specific stages

---

## Part 2: SQLMesh Integration Strategy

### **Recommendation: IMPLEMENT**
**Why**: Your transform layer is *ideal* for SQLMesh. Immediate benefits:

### 2.1 Model the Transform as SQLMesh Projects

**Current DuckDB structure → SQLMesh models**:

```
src/sqlmesh_project/
├── models/
│   ├── staging/
│   │   ├── stg_revenue.sql           # Sanitized + typed raw revenue
│   │   ├── stg_backlog.sql
│   │   ├── stg_gl.sql
│   │   ├── map_customer.sql          # Mapping snapshots
│   │   ├── map_item.sql
│   │   └── map_item_group.sql
│   ├── intermediate/
│   │   ├── revenue_enriched.sql      # Join raw + mappings
│   │   ├── backlog_enriched.sql      # Add FX conversion
│   │   └── gl_enriched.sql
│   └── marts/
│       ├── curated_revenue.sql       # Final tables
│       ├── curated_backlog.sql
│       ├── curated_gl.sql
│       ├── revenue_by_customer.sql   # Monthly summaries
│       ├── ytd_revenue_by_customer.sql  # YTD aggregations
│       └── ytd_gl_by_category.sql
├── tests/
│   ├── test_revenue_not_null.sql     # Assert no-nulls in key columns
│   ├── test_revenue_amounts_positive.sql
│   ├── test_revenue_mapping_coverage.sql
│   └── test_cumulative_reconciliation.sql
├── macros/
│   ├── sanitize_columns.sql          # Reusable logic
│   ├── enrich_mapping.sql
│   └── fx_convert.sql
└── sqlmesh.yml                       # Project config
    └── environment configs (dev, staging, prod)
```

### 2.2 Example: Convert Transform.py Stage to SQLMesh

**Current (transform.py)**:
```python
con.execute("""
    CREATE TABLE curated_revenue AS
    SELECT
        r.date,
        r.customer_code,
        r.item_code,
        r.site_code,
        r.order_number,
        c.customer_name,
        c.customer_segment,
        i.item_name,
        i.product_family,
        r.revenue_amount,
        r.revenue_amount * c.mapping_fx_rate AS revenue_reporting_currency,
        CURRENT_DATE AS report_date
    FROM staged_revenue r
    LEFT JOIN map_customer c ON r.customer_code = c.customer_code
    LEFT JOIN map_item i ON r.item_code = i.item_code
    WHERE r.date >= CURRENT_DATE - INTERVAL '1 month'
""")
```

**SQLMesh (models/marts/curated_revenue.sql)**:
```sql
-- config:
--   kind: table
--   materialization: parquet  # Write to .parquet directly
--   grain:
--     - order_number
--     - date
--   audits:
--     - max_length_audit
--   columns:
--     revenue_amount:
--       checks:
--         - min_length: 1
--         - sql: col >= 0

SELECT
    r.date,
    r.customer_code,
    r.item_code,
    r.site_code,
    r.order_number,
    c.customer_name,
    c.customer_segment,
    i.item_name,
    i.product_family,
    r.revenue_amount,
    r.revenue_amount * COALESCE(c.mapping_fx_rate, 1.0) AS revenue_reporting_currency,
    CURRENT_DATE AS report_date
FROM {{ ref('stg_revenue') }} r
LEFT JOIN {{ ref('map_customer') }} c 
    ON r.customer_code = c.customer_code
LEFT JOIN {{ ref('map_item') }} i 
    ON r.item_code = i.item_code
WHERE r.date >= CURRENT_DATE - INTERVAL '1 month'
```

### 2.3 Key SQLMesh Benefits in Your Context

| Benefit | Current | SQLMesh | Impact |
|---------|---------|---------|--------|
| **SQL Versioning** | N/A | Git tracking of each model | Audit trail; rollback failed transforms |
| **Incremental Materialization** | Full refresh every month | Append/merge mode | Faster runs; cheaper storage |
| **Testing** | Manual pandas checks | Built-in SQL assertions | Catch mapping gaps before export |
| **Column-Level Lineage** | None | Auto-tracked | "Where did this column come from?" |
| **Environment Parity** | Manual (dev/staging/prod) | Automatic via environments | Consistent behavior |
| **Visibility** | Console logs | Web UI + Slack alerts | Non-technical users understand status |

### 2.4 Integration Path (Phase 1)

1. **Create SQLMesh project skeleton**:
   ```bash
   sqlmesh init src/sqlmesh_project --duckdb
   ```

2. **Migrate Stage 2 (raw → staged tables)** first:
   - Move `staged_revenue.sql`, `staged_backlog.sql`, `staged_gl.sql` 
   - Test assertions for NOT NULL columns
   - Validate row counts match current

3. **Add test cases**:
   ```sql
   -- tests/assert_revenue_mapping_coverage.sql
   SELECT COUNT(*)
   FROM {{ ref('curated_revenue') }}
   WHERE mapping_status = 'UNMAPPED' AND revenue_amount > 1000
   HAVING COUNT(*) > {{ get_config('max_unmapped_rows', 0) }}
   ```

4. **Hook into run.py**:
   ```python
   from sqlmesh.cli import run as sqlmesh_run
   
   def run_transform(month: str, config: dict):
       # Set environment variables for SQLMesh
       os.environ['SM_CURATED_MONTH'] = month
       os.environ['SM_FX_RATE'] = config['transform']['fx_rate']
       
       # Run SQLMesh plan & apply
       sqlmesh_run(['plan', 'apply', '--auto-approve'])
   ```

---

## Part 3: Dagster Integration Strategy

### **Recommendation: IMPLEMENT** (if you want scheduling/monitoring)
**Why**: Your pipeline is modular but lacks orchestration, error recovery, and observability.

### 3.1 Model Your Pipeline as Dagster Assets

```
src/dagster_project/
├── dagster_project/
│   ├── assets/
│   │   ├── downloads.py       # QAD download ops
│   │   ├── validation.py      # Validation runner
│   │   ├── transform.py       # SQLMesh invoke or DuckDB
│   │   ├── export.py          # Parquet/CSV export
│   │   └── reporting.py       # Excel generation
│   ├── jobs/
│   │   └── monthly_pipeline.py  # Asset dependencies + scheduling
│   ├── sensors/
│   │   ├── raw_files_sensor.py  # Trigger on new raw files
│   │   └── schedule_monthly.py  # Cron: 1st of month
│   └── resources/
│       ├── duckdb_resource.py
│       ├── config_resource.py
│       └── logger_resource.py
└── pyproject.toml
```

### 3.2 Example: Pipeline as Dagster Assets

```python
# assets/pipeline.py
from dagster import asset, In, Out, multi_asset, DynamicOut, DynamicOutput
from datetime import datetime

@asset
def raw_files_prepared(context, config_resource) -> dict:
    """Verify raw files exist for month; emit metadata."""
    month = config_resource.current_month
    paths = config_resource.get_raw_paths(month)
    
    for file_key, path in paths.items():
        assert path.exists(), f"Missing {file_key} for {month}"
    
    context.log.info(f"Raw files ready for {month}")
    return {"month": month, "file_count": len(paths)}

@asset
def validation_passed(context, raw_files_prepared) -> dict:
    """Run validation; fail pipeline if checks fail."""
    runner = ValidationRunner(raw_files_prepared["month"], config)
    report = runner.run()  # Raises ValidationFailedError on issues
    
    context.log.info(f"Validation passed: {len(report.warnings)} warnings")
    return {
        "month": raw_files_prepared["month"],
        "row_counts": report.row_counts
    }

@asset
def curated_tables(context, validation_passed) -> dict:
    """Execute SQLMesh transform."""
    month = validation_passed["month"]
    # This is where SQLMesh runs: sqlmesh run plan + apply
    result = sqlmesh_runner.execute_plan(month)
    
    context.log.info(f"Transform complete: {result.total_rows} rows")
    return {
        "month": month,
        "tables": result.table_names,
        "row_counts": result.row_counts
    }

@asset
def export_complete(context, curated_tables) -> dict:
    """Export to Parquet + CSV."""
    # run_export() from current code
    export_result = run_export(curated_tables["month"], config)
    
    context.log.info(f"Exported {len(export_result.output_files)} files")
    return {
        "month": curated_tables["month"],
        "files": export_result.output_files
    }

@asset
def excel_report_generated(context, export_complete) -> dict:
    """Generate Excel report."""
    report_path = run_report(export_complete["month"], config, export_complete)
    
    context.log.info(f"Report: {report_path}")
    return {"report_path": str(report_path)}

# ===== JOB DEFINITION =====
from dagster import define_asset_job, schedule

monthly_job = define_asset_job(
    name="monthly_reporting_pipeline",
    description="Full monthly ETL from raw → export → report",
)

@schedule(
    job=monthly_job,
    cron_schedule="0 2 1 * *",  # 2 AM on 1st of each month
    description="Monthly report generation"
)
def schedule_monthly_job(context):
    return {}
```

### 3.3 Running with Dagster

```bash
# Development UI
dagster dev

# Production daemon
dagster-daemon run

# Trigger manually
dagster asset materialize --select export_complete
```

### 3.4 Key Dagster Benefits

| Feature | Current | Dagster | Benefit |
|---------|---------|---------|---------|
| **Scheduling** | Manual CLI | Cron + sensors | Automatic monthly runs |
| **Error Recovery** | Manual re-run | Backfill UI | Re-run failed stages without restart |
| **Alerts** | None | Slack/PagerDuty | Ops team notified of failures |
| **Data Lineage** | JSON manifest | Interactive graph | Visual dependency DAG |
| **Sensor Trigger** | None | File sensors | Trigger on new raw files |
| **Multi-Environment** | Manual config switching | Resource configs | Dev/staging/prod in same codebase |
| **Resource Pooling** | Each run creates new connection | Managed resources | Reuse DB connections, auth creds |

### 3.5 Example: Error Recovery & Retry Logic

```python
from dagster import RetryPolicy, Backoff

@asset(
    retry_policy=RetryPolicy(
        max_retries=2,
        delay=300  # Wait 5 min between retries
    ),
    config_schema={
        "timeout_seconds": {"type": "Int", "default": 600}
    }
)
def qad_download(context, config_resource) -> dict:
    """Download files from QAD; retry on network failure."""
    timeout = context.op_config["timeout_seconds"]
    downloader = QADDownloader(config_resource.qad_settings)
    result = downloader.download_all(timeout=timeout)
    
    if result.failed_files:
        context.log.warning(f"Failed: {result.failed_files}")
        # Dagster will retry; if still failing, the asset fails
    
    return {"downloaded_files": result.successful_files}
```

---

## Part 4: Polars Integration Strategy

### **Recommendation: SELECTIVE**
**Why**: Polars is fast, but DuckDB already handles your data well. Use for specific operations only.

### 4.1 Where Polars Adds Value (HIGH PRIORITY)

#### **1. Complex Mapping Joins** (if mappings are large)
**Current**: DuckDB left joins in SQL
**With Polars**: 
```python
import polars as pl

def enrich_revenue_with_mappings(raw_df: pl.DataFrame, mappings_dir: Path) -> pl.DataFrame:
    """Join revenue with customer + item + site mappings (Polars is faster for repeated joins)."""
    
    # Load mappings (cached if already in memory)
    customer_map = pl.read_csv(mappings_dir / "customer_mapping.csv")
    item_map = pl.read_csv(mappings_dir / "item_mapping.csv")
    site_map = pl.read_csv(mappings_dir / "site_mapping.csv")
    
    # Chain joins with validation
    result = (
        raw_df
        .join(customer_map, left_on="customer_code", right_on="customer_code", how="left")
        .join(item_map, left_on="item_code", right_on="item_code", how="left")
        .join(site_map, left_on="site_code", right_on="site_code", how="left")
        .with_columns([
            pl.col("revenue_amount").fill_null(0).clip(min_value=0),
            (pl.col("revenue_amount") * pl.col("fx_rate")).alias("revenue_reporting_currency")
        ])
    )
    
    return result
```

**When**: If mapping tables are > 100K rows; otherwise DuckDB is simpler.

#### **2. Data Quality Profiling**
**Current**: Manual validation.py checks
**With Polars**:
```python
def profile_raw_data(df: pl.DataFrame, expected_schema: dict) -> dict:
    """Generate quick data quality metrics."""
    return {
        "total_rows": df.height,
        "columns": df.columns,
        "null_counts": df.null_count().to_dicts()[0],
        "duplicates": {
            "order_number": df.select("order_number").n_unique() - df.height,
            "customer_code": df.select("customer_code").n_unique(),
        },
        "numeric_stats": {
            col: {
                "min": df[col].min(),
                "max": df[col].max(),
                "median": df[col].median(),
                "stddev": df[col].std()
            }
            for col in df.select(pl.col(pl.Numeric)).columns
        }
    }
```

#### **3. Anonymization (Replace Pandas)**
**Current**: Cost set processor uses Pandas
**With Polars**:
```python
def anonymize_cost_set(df: pl.DataFrame) -> pl.DataFrame:
    """Replace Pandas in cost_set_processor.py with Polars."""
    return (
        df
        .with_columns([
            # Text masking
            pl.col("Cost Set").map_elements(mask_costset).alias("Cost Set"),
            pl.col("Item").map_elements(mask_item).alias("Item"),
            # Numeric synthesis
            pl.col("Cost Total").map_elements(lambda x: synthesize_numeric(x, seed=42)).alias("Cost Total"),
        ])
    )
```

### 4.2 Where Polars is OVERKILL (DON'T USE)

| Operation | Use | Why |
|-----------|-----|-----|
| Raw → staged (select, cast, trim) | DuckDB | Single read_xlsx + SQL is simpler |
| Large table export (Parquet) | DuckDB COPY | DuckDB's I/O is fine; polars adds overhead |
| YTD cumulative aggregation | DuckDB | SQL window functions are cleaner |
| Simple filtering/aggregation | DuckDB | No performance benefit |

### 4.3 Integration Path (Phase 2, Optional)

1. **Keep DuckDB as primary** (easier to version with SQLMesh)
2. **Add Polars for mapping enrichment** in a macro or Dagster op:
   ```python
   # sqlmesh_project/macros/enrich_with_polars.py
   # OR: dagster_project/assets/enrichment.py
   ```
3. **Use Polars for validation reporting** (quick profiling stats)
4. **Replace Pandas in anonymize/** with Polars

---

## Part 5: Implementation Roadmap

### **Phase 1: SQLMesh (Weeks 1-4)** ⭐⭐⭐ PRIORITY

**Goal**: Replace src/transform.py with versioned SQL models

**Steps**:
1. Initialize SQLMesh project
2. Migrate stages 2–4 (raw → staged → enriched → curated)
3. Add data tests (NOT NULL, referential integrity)
4. Integrate with run.py
5. Run parallel with old code; compare row counts
6. Deprecate transform.py

**Effort**: ~40 hours  
**ROI**: Immediate (versioning, testing, faster development)

---

### **Phase 2: Dagster (Weeks 5-8)** ⭐⭐ HIGH

**Goal**: Add scheduling, observability, error recovery

**Steps**:
1. Model pipeline as Dagster assets
2. Add monthly cron schedule
3. Add file sensors for raw file uploads
4. Set up Slack alerts
5. Build run reconciliation (manifest validation)
6. Add manual trigger UI (Dagster Cloud or local Webserver)

**Effort**: ~30 hours  
**ROI**: High (no more manual menu CLI; ops visibility)

---

### **Phase 3: Polars Optimization (Weeks 9-10)** ⭐ OPTIONAL

**Goal**: Faster complex transformations + better data profiling

**Steps**:
1. Profile current run times (which stage is slowest?)
2. If mapping joins are bottleneck: implement Polars enrichment
3. Replace anonymize/ Pandas with Polars
4. Add data quality metrics dashboard

**Effort**: ~15 hours  
**ROI**: Medium (nice-to-have unless performance is an issue)

---

## Part 6: Migration Strategy (Minimal Disruption)

### **Gradual Rollout**

**Week 1-2**: SQLMesh in parallel
- Create sqlmesh_project/
- Migrate Stage 2 only (raw → staged)
- Keep old transform.py active; run both, compare row counts
- Deploy only if matching

**Week 3-4**: Full SQLMesh migration
- Migrate stages 3–5 (enriched → curated → cumulative views)
- Update run.py to call SQLMesh
- Deprecate old transform.py (but keep in git history)

**Week 5-6**: Dagster integration
- Wrap SQLMesh + export + report as Dagster assets
- Add schedule; test with dry-run
- If OK, replace manual CLI with Dagster

**Week 7+**: Optimization & polish
- Polars for hot-path joins
- Add alerting
- Build dashboard

---

## Part 7: Concrete First-Step Example

### **SQLMesh Project Initialization**

```bash
cd /data/code/reporting-automation
sqlmesh init src/sqlmesh_project --duckdb

# Or: Manual setup
mkdir -p src/sqlmesh_project/{models/{staging,intermediate,marts},tests,macros}
cat > src/sqlmesh_project/sqlmesh.yml << 'EOF'
project: reporting_automation
model_defaults:
  dialect: duckdb
  materialization: table

environments:
  dev:
    this: dev_models
  prod:
    this: prod_models

default_environment: dev
EOF

# First model: stg_revenue
cat > src/sqlmesh_project/models/staging/stg_revenue.sql << 'EOF'
-- config:
--   kind: view

SELECT
  date,
  customer_code,
  item_code,
  site_code,
  order_number,
  revenue_amount,
  quantity,
  currency
FROM read_xlsx('{raw_revenue_path}', header=True, sheet='{excel_sheet}')
WHERE revenue_amount > 0
EOF

# Test: revenue amounts are positive
cat > src/sqlmesh_project/tests/assert_revenue_positive.sql << 'EOF'
SELECT COUNT(*) as failures
FROM {{ ref('stg_revenue') }}
WHERE revenue_amount <= 0
HAVING COUNT(*) > 0
EOF

# Run plan
sqlmesh plan
sqlmesh apply
```

### **Quick Validation**

```python
# In run.py, after transform
from sqlmesh.cli import run as sqlmesh_run

def run_transform_v2(month: str, config: dict):
    os.chdir('src/sqlmesh_project')
    result = sqlmesh_run(['plan', 'apply', '--auto-approve'])
    os.chdir('../..')
    
    # Verify row counts
    assert result.exit_code == 0, f"SQLMesh failed: {result.stderr}"
    print(f"✓ SQLMesh run complete")
```

---

## Part 8: FAQ

### **Q: Will this break existing reports?**
**A**: No. Both SQLMesh and Dagster integrate *with* existing code. You run them in parallel first, validate row counts match, then switch over.

### **Q: Do I need all three tools?**
**A**: No. Prioritization:
- **Must-have**: SQLMesh (replaces transform.py; immediate benefits)
- **Should-have**: Dagster (if you want scheduling + error recovery)
- **Nice-to-have**: Polars (only if profiling shows joins are slow)

### **Q: Will this add complexity?**
**A**: Yes, temporarily. But:
- SQLMesh reduces transform.py complexity (modular, testable SQL)
- Dagster replaces manual CLI menu (clearer, self-documenting)
- Polars is optional

Overall: **Trade 3 weeks of setup for 3+ months of maintenance savings.**

### **Q: What about the anonymization module?**
**A**: Leave as-is for now. Polars can speed it up later if needed. Keep in separate module; integrate into Dagster pipeline as a downstream job if needed.

### **Q: Cost?**
**A**: All three are open-source. Dagster has optional Cloud/premium tiers, but local Webserver is free.

---

## Part 9: Summary Table

| Tool | Current Gap | What It Solves | Effort | ROI |
|------|-------------|----------------|--------|-----|
| **SQLMesh** | No SQL versioning | Version control, testing, incremental builds | High | Very High |
| **Dagster** | Manual orchestration | Scheduling, error recovery, observability | Medium | High |
| **Polars** | Slow joins (maybe) | Performance optimization, profiling | Low | Medium |

---

## Next Steps

1. **Review this document** with your team
2. **Profile transform.py** to identify bottlenecks (measure time per stage)
3. **Start Phase 1**: Initialize SQLMesh; migrate one stage (stg_revenue)
4. **Validate**: Run parallel; compare row counts
5. **Iterate**: Migrate remaining stages; add tests
6. **Plan Phase 2**: Dagster integration (if buy-in for scheduling)

---

## References

- **SQLMesh Docs**: https://sqlmesh.readthedocs.io/
- **Dagster Docs**: https://docs.dagster.io/
- **Polars Docs**: https://docs.pola.rs/
- **DuckDB Docs**: https://duckdb.org/docs/

---

## Questions?

Feel free to ask about specific integration points, or request a demo implementation for any of these tools.
