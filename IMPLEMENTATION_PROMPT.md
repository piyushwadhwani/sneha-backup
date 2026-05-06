# Implementation Prompt: SQLMesh + Dagster + Polars Integration

## Context

**Project**: Reporting Automation (QAD → Revenue/GL/Backlog → Reports)  
**Current Stack**: Python 3.10+, DuckDB (in-memory), DuckDB SQL transforms, Pandas, manual CLI orchestration  
**Current State**: Monolithic `src/transform.py` (300+ lines), manual monthly menu-driven pipeline  
**Goal**: Modularize transforms with SQLMesh, add scheduling/observability with Dagster, optimize with Polars where needed

---

## Phase 1: SQLMesh Implementation (Weeks 1-4)

### Objective
Replace `src/transform.py` (hardcoded DuckDB SQL) with versioned, testable SQL models in SQLMesh. Keep existing `run.py` intact; hook SQLMesh in place of `run_transform()`.

### Prerequisites
- SQLMesh installed: `pip install sqlmesh`
- DuckDB configured as backend
- Git initialized (for model versioning)
- Read RECOMMENDATIONS.md for context

### Deliverables

#### 1.1 SQLMesh Project Structure
Create the following directory structure:

```
src/sqlmesh_project/
├── models/
│   ├── __init__.py
│   ├── staging/
│   │   ├── __init__.py
│   │   ├── stg_revenue.sql
│   │   ├── stg_backlog.sql
│   │   ├── stg_gl.sql
│   │   ├── map_customer.sql
│   │   ├── map_account.sql
│   │   ├── map_item.sql
│   │   ├── map_site.sql
│   │   └── map_item_group.sql
│   ├── intermediate/
│   │   ├── __init__.py
│   │   ├── revenue_enriched.sql
│   │   ├── backlog_enriched.sql
│   │   └── gl_enriched.sql
│   └── marts/
│       ├── __init__.py
│       ├── curated_revenue.sql
│       ├── curated_backlog.sql
│       ├── curated_gl.sql
│       ├── cumulative_revenue.sql
│       ├── cumulative_backlog.sql
│       ├── cumulative_gl.sql
│       ├── revenue_by_customer.sql
│       ├── revenue_by_product.sql
│       ├── revenue_by_region.sql
│       ├── ytd_revenue_by_customer.sql
│       ├── ytd_revenue_by_product.sql
│       ├── ytd_revenue_by_month.sql
│       ├── ytd_gl_by_category.sql
│       ├── gl_summary.sql
│       └── gl_by_category.sql
├── macros/
│   ├── __init__.py
│   ├── sanitize_columns.sql
│   ├── enrich_with_mapping.sql
│   └── fx_convert.sql
├── tests/
│   ├── __init__.py
│   ├── test_revenue_not_null.sql
│   ├── test_revenue_positive_amounts.sql
│   ├── test_backlog_not_null.sql
│   ├── test_gl_balance.sql
│   ├── test_mapping_coverage.sql
│   ├── test_cumulative_reconciliation.sql
│   └── test_duplicate_orders.sql
├── sqlmesh.yml
└── dbt_project.yml  # (optional, for compatibility)
```

#### 1.2 Create sqlmesh.yml Configuration

File: `src/sqlmesh_project/sqlmesh.yml`

```yaml
project: reporting_automation
description: "Monthly reporting ETL with versioned SQL models"

model_defaults:
  dialect: duckdb
  materialization: table
  on_destructive_change: allow
  storage_format: parquet

environments:
  dev:
    this: dev_models
    console: true
  staging:
    this: staging_models
  prod:
    this: prod_models

default_environment: dev

variables:
  report_month: "2025-01"
  fx_rate: 1.35
  excel_data_sheet: "Sheet1"
```

#### 1.3 Staging Models (Sanitize + Type Raw Inputs)

**File**: `src/sqlmesh_project/models/staging/stg_revenue.sql`

```sql
-- config:
--   kind: table
--   columns:
--     revenue_amount:
--       type: decimal(15, 2)
--       checks:
--         - sql: "col >= 0"
--     date:
--       type: date
--       checks:
--         - not_null
--     customer_code:
--       type: varchar
--       checks:
--         - not_null

SELECT
  NULLIF(TRIM(CAST(date AS VARCHAR)), '') AS date,
  NULLIF(TRIM(CAST(customer_code AS VARCHAR)), '') AS customer_code,
  NULLIF(TRIM(CAST(item_code AS VARCHAR)), '') AS item_code,
  NULLIF(TRIM(CAST(site_code AS VARCHAR)), '') AS site_code,
  NULLIF(TRIM(CAST(order_number AS VARCHAR)), '') AS order_number,
  CAST(revenue_amount AS DECIMAL(15, 2)) AS revenue_amount,
  CAST(quantity AS DECIMAL(15, 4)) AS quantity,
  TRIM(currency) AS currency
FROM read_xlsx(
  '{{ env_var("RAW_REVENUE_PATH") }}',
  header=True,
  sheet='{{ var("excel_data_sheet") }}'
)
WHERE CAST(revenue_amount AS DECIMAL(15, 2)) > 0
  AND CAST(date AS DATE) >= CURRENT_DATE - INTERVAL '2 months'
```

**File**: `src/sqlmesh_project/models/staging/stg_backlog.sql`

```sql
-- config:
--   kind: table
--   columns:
--     order_value:
--       type: decimal(15, 2)
--       checks:
--         - sql: "col >= 0"
--     snapshot_date:
--       type: date
--       checks:
--         - not_null

SELECT
  NULLIF(TRIM(CAST(snapshot_date AS VARCHAR)), '') AS snapshot_date,
  NULLIF(TRIM(CAST(customer_code AS VARCHAR)), '') AS customer_code,
  NULLIF(TRIM(CAST(item_code AS VARCHAR)), '') AS item_code,
  NULLIF(TRIM(CAST(site_code AS VARCHAR)), '') AS site_code,
  NULLIF(TRIM(CAST(order_number AS VARCHAR)), '') AS order_number,
  CAST(order_value AS DECIMAL(15, 2)) AS order_value,
  CAST(quantity AS DECIMAL(15, 4)) AS quantity,
  CAST(expected_ship_date AS DATE) AS expected_ship_date
FROM read_xlsx(
  '{{ env_var("RAW_BACKLOG_PATH") }}',
  header=True,
  sheet='{{ var("excel_data_sheet") }}'
)
WHERE CAST(order_value AS DECIMAL(15, 2)) > 0
```

**File**: `src/sqlmesh_project/models/staging/stg_gl.sql`

```sql
-- config:
--   kind: table
--   columns:
--     debit:
--       type: decimal(15, 2)
--       checks:
--         - sql: "col >= 0"
--     credit:
--       type: decimal(15, 2)
--       checks:
--         - sql: "col >= 0"

SELECT
  NULLIF(TRIM(CAST(date AS VARCHAR)), '') AS date,
  NULLIF(TRIM(CAST(account_code AS VARCHAR)), '') AS account_code,
  TRIM(description) AS description,
  CAST(debit AS DECIMAL(15, 2)) AS debit,
  CAST(credit AS DECIMAL(15, 2)) AS credit,
  TRIM(reference) AS reference,
  TRIM(period) AS period,
  TRIM(journal_type) AS journal_type
FROM read_xlsx(
  '{{ env_var("RAW_GL_PATH") }}',
  header=True,
  sheet='{{ var("excel_data_sheet") }}'
)
WHERE (CAST(debit AS DECIMAL(15, 2)) > 0 OR CAST(credit AS DECIMAL(15, 2)) > 0)
```

**File**: `src/sqlmesh_project/models/staging/map_customer.sql`

```sql
-- config:
--   kind: table

SELECT DISTINCT
  TRIM(customer_code) AS customer_code,
  TRIM(customer_name) AS customer_name,
  TRIM(region) AS customer_region,
  TRIM(segment) AS customer_segment,
  CAST(NULL AS DECIMAL(5, 2)) AS mapping_fx_rate
FROM read_xlsx(
  '{{ env_var("SNAPSHOT_DIR") }}/customer_mapping.xlsx',
  header=True,
  sheet='{{ var("excel_data_sheet") }}'
)
WHERE TRIM(customer_code) IS NOT NULL
```

**File**: `src/sqlmesh_project/models/staging/map_item.sql`

```sql
-- config:
--   kind: table

SELECT DISTINCT
  TRIM(item_code) AS item_code,
  TRIM(item_name) AS item_name,
  TRIM(product_family) AS product_family,
  TRIM(product_line) AS product_line
FROM read_xlsx(
  '{{ env_var("SNAPSHOT_DIR") }}/item_mapping.xlsx',
  header=True,
  sheet='{{ var("excel_data_sheet") }}'
)
WHERE TRIM(item_code) IS NOT NULL
```

**File**: `src/sqlmesh_project/models/staging/map_site.sql`

```sql
-- config:
--   kind: table

SELECT DISTINCT
  TRIM(site_code) AS site_code,
  TRIM(site_name) AS site_name,
  TRIM(region) AS site_region,
  TRIM(country) AS site_country,
  COALESCE(TRIM(reporting_currency), TRIM(currency), 'USD') AS reporting_currency
FROM read_xlsx(
  '{{ env_var("SNAPSHOT_DIR") }}/site_mapping.xlsx',
  header=True,
  sheet='{{ var("excel_data_sheet") }}'
)
WHERE TRIM(site_code) IS NOT NULL
```

#### 1.4 Intermediate Models (Enrichment with Mappings)

**File**: `src/sqlmesh_project/models/intermediate/revenue_enriched.sql`

```sql
-- config:
--   kind: table
--   grain:
--     - order_number
--     - date

SELECT
  r.date,
  r.customer_code,
  r.item_code,
  r.site_code,
  r.order_number,
  c.customer_name,
  c.customer_region,
  c.customer_segment,
  i.item_name,
  i.product_family,
  i.product_line,
  s.site_name,
  s.site_region,
  s.site_country,
  s.reporting_currency,
  r.revenue_amount,
  r.revenue_amount * COALESCE(c.mapping_fx_rate, {{ var("fx_rate") }}) AS revenue_reporting_currency,
  r.quantity,
  r.currency,
  CASE WHEN c.customer_code IS NULL THEN 'UNMAPPED' ELSE 'MAPPED' END AS mapping_status
FROM {{ ref('stg_revenue') }} r
LEFT JOIN {{ ref('map_customer') }} c ON r.customer_code = c.customer_code
LEFT JOIN {{ ref('map_item') }} i ON r.item_code = i.item_code
LEFT JOIN {{ ref('map_site') }} s ON r.site_code = s.site_code
WHERE r.date IS NOT NULL
  AND r.customer_code IS NOT NULL
  AND r.revenue_amount IS NOT NULL
```

**File**: `src/sqlmesh_project/models/intermediate/gl_enriched.sql`

```sql
-- config:
--   kind: table

SELECT
  g.date,
  g.account_code,
  g.description,
  g.debit,
  g.credit,
  g.debit - g.credit AS net_amount,
  g.reference,
  g.period,
  g.journal_type,
  a.account_name,
  a.category,
  CASE WHEN a.account_code IS NULL THEN 'UNMAPPED' ELSE 'MAPPED' END AS mapping_status
FROM {{ ref('stg_gl') }} g
LEFT JOIN {{ ref('map_account') }} a ON g.account_code = a.account_code
WHERE g.date IS NOT NULL
  AND g.account_code IS NOT NULL
```

#### 1.5 Mart Models (Final Curated Tables)

**File**: `src/sqlmesh_project/models/marts/curated_revenue.sql`

```sql
-- config:
--   kind: table
--   materialization: table
--   audits:
--     - assert_not_null:
--         columns: [order_number, date, customer_code, revenue_amount]

SELECT
  {{ var("report_month") }} AS report_month,
  r.date,
  r.customer_code,
  r.customer_name,
  r.customer_segment,
  r.customer_region,
  r.item_code,
  r.item_name,
  r.product_family,
  r.product_line,
  r.site_code,
  r.site_name,
  r.site_region,
  r.site_country,
  r.order_number,
  r.revenue_amount,
  r.revenue_reporting_currency,
  r.quantity,
  r.currency,
  r.reporting_currency,
  r.mapping_status,
  CURRENT_TIMESTAMP AS loaded_at
FROM {{ ref('revenue_enriched') }} r
WHERE DATE_TRUNC('month', r.date) = DATE_TRUNC('month', CAST('{{ var("report_month") }}-01' AS DATE))
```

**File**: `src/sqlmesh_project/models/marts/curated_backlog.sql`

```sql
-- config:
--   kind: table

SELECT
  {{ var("report_month") }} AS report_month,
  b.snapshot_date,
  b.customer_code,
  c.customer_name,
  c.customer_segment,
  c.customer_region,
  b.item_code,
  i.item_name,
  i.product_family,
  b.site_code,
  s.site_name,
  b.order_number,
  b.order_value,
  b.quantity,
  b.expected_ship_date,
  CASE WHEN c.customer_code IS NULL THEN 'UNMAPPED' ELSE 'MAPPED' END AS mapping_status,
  CURRENT_TIMESTAMP AS loaded_at
FROM {{ ref('stg_backlog') }} b
LEFT JOIN {{ ref('map_customer') }} c ON b.customer_code = c.customer_code
LEFT JOIN {{ ref('map_item') }} i ON b.item_code = i.item_code
LEFT JOIN {{ ref('map_site') }} s ON b.site_code = s.site_code
WHERE b.snapshot_date IS NOT NULL
  AND b.customer_code IS NOT NULL
```

**File**: `src/sqlmesh_project/models/marts/curated_gl.sql`

```sql
-- config:
--   kind: table

SELECT
  {{ var("report_month") }} AS report_month,
  g.date,
  g.account_code,
  g.account_name,
  g.category,
  g.description,
  g.debit,
  g.credit,
  g.net_amount,
  g.reference,
  g.period,
  g.journal_type,
  g.mapping_status,
  CURRENT_TIMESTAMP AS loaded_at
FROM {{ ref('gl_enriched') }} g
WHERE DATE_TRUNC('month', g.date) = DATE_TRUNC('month', CAST('{{ var("report_month") }}-01' AS DATE))
```

#### 1.6 Test Cases (Data Quality Assertions)

**File**: `src/sqlmesh_project/tests/test_revenue_not_null.sql`

```sql
-- Test: No NULL values in critical revenue columns
SELECT COUNT(*) as failures
FROM {{ ref('curated_revenue') }}
WHERE order_number IS NULL
  OR date IS NULL
  OR customer_code IS NULL
  OR revenue_amount IS NULL
HAVING COUNT(*) > 0
```

**File**: `src/sqlmesh_project/tests/test_revenue_positive_amounts.sql`

```sql
-- Test: All revenue amounts >= 0
SELECT COUNT(*) as failures
FROM {{ ref('curated_revenue') }}
WHERE revenue_amount < 0
HAVING COUNT(*) > 0
```

**File**: `src/sqlmesh_project/tests/test_mapping_coverage.sql`

```sql
-- Test: Alert if > 5% of revenue is UNMAPPED
SELECT COUNT(*) as unmapped_rows, COUNT(*) * 100.0 / (SELECT COUNT(*) FROM {{ ref('curated_revenue') }}) as pct_unmapped
FROM {{ ref('curated_revenue') }}
WHERE mapping_status = 'UNMAPPED'
HAVING pct_unmapped > 5
```

**File**: `src/sqlmesh_project/tests/test_duplicate_orders.sql`

```sql
-- Test: No duplicate order_number within same date + customer
SELECT order_number, date, customer_code, COUNT(*) as cnt
FROM {{ ref('curated_revenue') }}
GROUP BY order_number, date, customer_code
HAVING COUNT(*) > 1
```

#### 1.7 Integration with run.py

**File**: `src/run_sqlmesh.py` (new wrapper)

```python
"""
SQLMesh orchestration wrapper.
Replaces run_transform() from transform.py.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

try:
    from sqlmesh.cli import run_apply, run_plan, run_validate
    from sqlmesh.core import ModelError
except ImportError:
    raise ImportError("SQLMesh not installed. Run: pip install sqlmesh")


def setup_sqlmesh_env(month: str, config: dict) -> dict[str, str]:
    """Set environment variables for SQLMesh execution."""
    paths = config["paths"]
    env = os.environ.copy()
    
    env.update({
        "RAW_REVENUE_PATH": str(Path(paths["raw_revenue_path"]).resolve()),
        "RAW_BACKLOG_PATH": str(Path(paths["raw_backlog_path"]).resolve()),
        "RAW_GL_PATH": str(Path(paths["raw_gl_path"]).resolve()),
        "SNAPSHOT_DIR": str(Path(paths["snapshot_dir"]).resolve()),
        "SM_REPORT_MONTH": month,
        "SM_FX_RATE": str(config.get("transform", {}).get("fx_rate", 1.35)),
        "SM_EXCEL_DATA_SHEET": str(config.get("transform", {}).get("excel_data_sheet", "Sheet1")),
    })
    
    return env


def run_sqlmesh_transform(month: str, config: dict) -> dict[str, Any]:
    """
    Execute SQLMesh plan and apply models.
    Returns: dict with table_names, row_counts, warnings
    """
    sm_project_path = Path(__file__).resolve().parent / "sqlmesh_project"
    if not sm_project_path.exists():
        raise FileNotFoundError(f"SQLMesh project not found at {sm_project_path}")
    
    env = setup_sqlmesh_env(month, config)
    os.chdir(sm_project_path)
    
    try:
        # Validate models
        print("Running SQLMesh validation...")
        run_validate(paths=[str(sm_project_path)])
        
        # Create and review plan
        print("Creating SQLMesh plan...")
        plan = run_plan(
            environment="prod",
            create_from="dev",
            skip_tests=False
        )
        
        # Apply plan
        print("Applying SQLMesh models...")
        run_apply(skip_confirmation=True)
        
        # Collect metadata
        result = {
            "status": "success",
            "table_names": ["curated_revenue", "curated_backlog", "curated_gl"],
            "warnings": []
        }
        
        return result
    
    except ModelError as e:
        raise Exception(f"SQLMesh model validation failed: {e}") from e
    finally:
        os.chdir(Path(__file__).resolve().parent.parent)


if __name__ == "__main__":
    # Test standalone
    from src.config_loader import load_settings
    config = load_settings()
    result = run_sqlmesh_transform("2025-01", config)
    print(f"Result: {result}")
```

#### 1.8 Update run.py to Call SQLMesh

Replace this in `src/run.py`:
```python
from src.transform import run_transform
```

With:
```python
# Try SQLMesh first; fall back to transform.py if needed
try:
    from src.run_sqlmesh import run_sqlmesh_transform as run_transform
except ImportError:
    from src.transform import run_transform
```

#### 1.9 Validation Checklist

**Before deploying SQLMesh models:**

```bash
# 1. Initialize DuckDB backend
cd src/sqlmesh_project
sqlmesh init --backend duckdb

# 2. Validate all models
sqlmesh validate

# 3. Run unit tests
sqlmesh test

# 4. Create plan (dry-run)
sqlmesh plan

# 5. Compare row counts vs. old transform.py
# Run both in parallel, compare:
#   - Total rows in curated_revenue
#   - Distinct customer codes
#   - Sum of revenue_amount
#   - Min/max dates

# 6. If matching, apply
sqlmesh apply --auto-approve

# 7. Export results
sqlmesh compile --json
```

---

## Phase 2: Dagster Implementation (Weeks 5-8)

### Objective
Wrap the pipeline as Dagster assets with scheduling, error recovery, and observability. Replace manual CLI menu with automatic execution.

### Prerequisites
- Dagster installed: `pip install dagster dagster-webserver`
- SQLMesh Phase 1 complete
- Slack workspace (for alerts) — optional

### Deliverables

#### 2.1 Dagster Project Structure

```
src/dagster_project/
├── dagster_project/
│   ├── __init__.py
│   ├── assets/
│   │   ├── __init__.py
│   │   ├── downloads.py        # QAD/SFTP/manual downloads
│   │   ├── validation.py       # Validation runner asset
│   │   ├── transform.py        # SQLMesh executor asset
│   │   ├── export.py           # Parquet/CSV export
│   │   ├── reporting.py        # Excel generation
│   │   └── manifest.py         # Metadata writer
│   ├── jobs/
│   │   ├── __init__.py
│   │   └── monthly_pipeline.py # Asset dependencies + schedule
│   ├── resources/
│   │   ├── __init__.py
│   │   ├── config_resource.py  # Config loader resource
│   │   ├── duckdb_resource.py  # DuckDB connection pool
│   │   └── logger_resource.py  # Structured logging
│   ├── sensors/
│   │   ├── __init__.py
│   │   ├── raw_files_sensor.py # Trigger on new raw files
│   │   └── schedule_monthly.py # Cron schedule
│   ├── utils/
│   │   ├── __init__.py
│   │   └── helpers.py          # Common functions
│   ├── ops/
│   │   └── __init__.py
│   └── definitions.py          # Main Dagster definitions file
└── pyproject.toml
```

#### 2.2 Asset Definitions (downloads.py)

**File**: `src/dagster_project/dagster_project/assets/downloads.py`

```python
"""
Download assets: QAD, SFTP, manual
"""
from dagster import asset, Output, DynamicOut, DynamicOutput, Field
from pathlib import Path
import logging

logger = logging.getLogger(__name__)


@asset(
    group_name="data_ingestion",
    description="Download files from QAD and place in raw_temp"
)
def qad_download(context, config_resource) -> dict:
    """Download monthly QAD files (revenue, backlog, GL)."""
    from src.downloaders.qad import QADReportDownloader
    from src.utils import setup_logger
    
    month = config_resource.current_month
    logger_obj = setup_logger(f"qad_download_{month}")
    
    downloader = QADReportDownloader(
        config=config_resource.qad_settings,
        logger=logger_obj
    )
    
    results = downloader.download_all(month=month)
    
    context.log.info(f"QAD download complete: {len(results)} files")
    
    return {
        "downloaded_files": results,
        "month": month,
        "file_count": len(results)
    }


@asset(
    group_name="data_ingestion",
    description="Verify SFTP files available (stub until implemented)"
)
def sftp_download(context, config_resource) -> dict:
    """Placeholder for SFTP downloader."""
    context.log.warning("SFTP downloader is a stub. Implement if needed.")
    return {"status": "skipped", "reason": "Not implemented"}


@asset(
    group_name="data_ingestion",
    description="Verify manually-placed files exist"
)
def manual_download_check(context, config_resource) -> dict:
    """Check if manual files exist in raw_temp."""
    month = config_resource.current_month
    raw_temp_dir = Path(config_resource.get_raw_temp_path(month))
    
    required_files = ["revenue.xlsx", "order_backlog.xlsx", "gl_transactions.xlsx"]
    found = []
    missing = []
    
    for filename in required_files:
        path = raw_temp_dir / filename
        if path.exists():
            found.append(filename)
        else:
            missing.append(filename)
    
    if missing:
        context.log.warning(f"Manual files missing: {missing}")
    
    context.log.info(f"Manual download check: {len(found)} found, {len(missing)} missing")
    
    return {
        "found_files": found,
        "missing_files": missing,
        "status": "ready" if not missing else "incomplete"
    }
```

#### 2.3 Asset: Validation

**File**: `src/dagster_project/dagster_project/assets/validation.py`

```python
"""
Data validation asset
"""
from dagster import asset, In
from pathlib import Path


@asset(
    group_name="data_quality",
    description="Run schema and data quality validation",
    ins={
        "raw_files": In(
            dagster_type=dict,
            description="Output from download assets"
        )
    }
)
def validation_report(context, config_resource, raw_files: dict) -> dict:
    """Execute validation runner against raw files."""
    from src.validate import ValidationRunner
    from src.utils import setup_logger
    
    month = config_resource.current_month
    config = config_resource.to_dict()
    logger_obj = setup_logger(f"validation_{month}")
    
    runner = ValidationRunner(month, config)
    report = runner.run()  # Raises ValidationFailedError if errors exist
    
    context.log.info(
        f"Validation passed: {len(report.warnings)} warnings, "
        f"{len(report.errors)} errors"
    )
    
    for warning in report.warnings:
        context.log.warning(f"  {warning}")
    
    return {
        "month": month,
        "passed": report.passed,
        "warnings": [str(w) for w in report.warnings],
        "row_counts": report.row_counts,
        "checks_run": report.checks_run
    }
```

#### 2.4 Asset: Transform (SQLMesh)

**File**: `src/dagster_project/dagster_project/assets/transform.py`

```python
"""
Transform asset: Execute SQLMesh models
"""
from dagster import asset, In, Field, ConfigurableResource, DagsterInvariantViolationError
from pathlib import Path
import subprocess
import os


@asset(
    group_name="transformation",
    description="Execute SQLMesh transform models",
    config_schema={
        "environment": Field(
            str,
            default_value="prod",
            description="SQLMesh environment (dev/staging/prod)"
        ),
        "skip_tests": Field(
            bool,
            default_value=False,
            description="Skip SQLMesh data tests"
        )
    },
    ins={
        "validation_report": In(
            dagster_type=dict,
            description="Validation report (must pass first)"
        )
    }
)
def sqlmesh_transform(context, config_resource, validation_report: dict) -> dict:
    """Execute SQLMesh plan and apply."""
    from src.run_sqlmesh import run_sqlmesh_transform, setup_sqlmesh_env
    
    month = config_resource.current_month
    config = config_resource.to_dict()
    
    context.log.info(f"Starting SQLMesh transform for {month}...")
    
    try:
        result = run_sqlmesh_transform(month, config)
        
        context.log.info(
            f"Transform complete: {len(result.get('table_names', []))} tables, "
            f"{len(result.get('warnings', []))} warnings"
        )
        
        for warning in result.get("warnings", []):
            context.log.warning(f"  {warning}")
        
        return {
            "month": month,
            "status": "success",
            "table_names": result.get("table_names", []),
            "warnings": result.get("warnings", [])
        }
    
    except Exception as e:
        context.log.error(f"SQLMesh transform failed: {e}")
        raise DagsterInvariantViolationError(f"Transform failed: {e}") from e
```

#### 2.5 Asset: Export

**File**: `src/dagster_project/dagster_project/assets/export.py`

```python
"""
Export asset: Write to Parquet/CSV
"""
from dagster import asset, In


@asset(
    group_name="export",
    description="Export curated tables to Parquet and CSV",
    ins={
        "transform_result": In(
            dagster_type=dict,
            description="SQLMesh transform output"
        )
    }
)
def export_artifacts(context, config_resource, transform_result: dict) -> dict:
    """Export curated tables to Parquet and CSV."""
    from src.export import run_export
    from src.transform import TransformResult
    
    month = transform_result["month"]
    config = config_resource.to_dict()
    
    context.log.info(f"Exporting curated tables for {month}...")
    
    try:
        # Note: This requires adapting run_export to work with SQLMesh output
        # For now, create a minimal result object
        export_result = run_export(month, config)
        
        context.log.info(
            f"Export complete: {len(export_result.output_files)} files, "
            f"{export_result.total_rows_exported} rows"
        )
        
        return {
            "month": month,
            "files_exported": list(export_result.output_files.keys()),
            "total_rows": export_result.total_rows_exported,
            "curated_dir": export_result.curated_dir
        }
    
    except Exception as e:
        context.log.error(f"Export failed: {e}")
        raise
```

#### 2.6 Asset: Reporting

**File**: `src/dagster_project/dagster_project/assets/reporting.py`

```python
"""
Reporting asset: Generate Excel report
"""
from dagster import asset, In
from pathlib import Path


@asset(
    group_name="reporting",
    description="Generate Excel report from exports",
    ins={
        "export_artifacts": In(
            dagster_type=dict,
            description="Export output"
        )
    }
)
def excel_report(context, config_resource, export_artifacts: dict) -> dict:
    """Generate Excel report."""
    from src.report import run_report
    
    month = export_artifacts["month"]
    config = config_resource.to_dict()
    
    context.log.info(f"Generating Excel report for {month}...")
    
    try:
        report_path = run_report(month, config, {})
        
        context.log.info(f"Report generated: {report_path}")
        
        return {
            "month": month,
            "report_path": str(report_path),
            "file_size_mb": Path(report_path).stat().st_size / (1024 * 1024)
        }
    
    except Exception as e:
        context.log.error(f"Report generation failed: {e}")
        raise
```

#### 2.7 Definitions File (Job + Schedule)

**File**: `src/dagster_project/dagster_project/definitions.py`

```python
"""
Main Dagster definitions: assets, jobs, schedules, sensors
"""
from dagster import (
    Definitions,
    define_asset_job,
    schedule,
    sensor,
    build_schedule_context,
    SkipReason,
    DefaultSensorStatus,
)
from pathlib import Path
import os

# Import all assets
from .assets.downloads import qad_download, manual_download_check, sftp_download
from .assets.validation import validation_report
from .assets.transform import sqlmesh_transform
from .assets.export import export_artifacts
from .assets.reporting import excel_report

# Import resources
from .resources.config_resource import ConfigResource
from .resources.logger_resource import LoggerResource


# ===== JOBS =====

monthly_job = define_asset_job(
    name="monthly_reporting_pipeline",
    description="Full monthly ETL: download → validate → transform → export → report",
    selection=[
        qad_download,
        manual_download_check,
        validation_report,
        sqlmesh_transform,
        export_artifacts,
        excel_report,
    ]
)


# ===== SCHEDULES =====

@schedule(
    job=monthly_job,
    cron_schedule="0 2 1 * *",  # 2 AM on 1st of month
    description="Monthly reporting pipeline (automatic)",
)
def schedule_monthly_pipeline(context):
    """Trigger monthly pipeline on 1st of each month."""
    return {}


# ===== SENSORS =====

@sensor(
    job=monthly_job,
    description="Trigger pipeline when raw files are uploaded",
    default_status=DefaultSensorStatus.STOPPED,  # Enable manually
)
def raw_files_uploaded_sensor(context):
    """Watch raw_temp folder for new files."""
    from .resources.config_resource import ConfigResource
    
    config_resource = ConfigResource()
    raw_temp_path = Path(config_resource.get_raw_temp_path(config_resource.current_month))
    
    # Check if any .xlsx files exist
    xlsx_files = list(raw_temp_path.glob("*.xlsx"))
    
    if xlsx_files:
        context.log.info(f"Detected {len(xlsx_files)} new files in {raw_temp_path}")
        return []  # Run the job; Dagster handles state
    
    return SkipReason("No new raw files detected")


# ===== RESOURCES =====

resources = {
    "config_resource": ConfigResource(),
    "logger_resource": LoggerResource(),
}


# ===== DEFINITIONS =====

defs = Definitions(
    assets=[
        qad_download,
        manual_download_check,
        sftp_download,
        validation_report,
        sqlmesh_transform,
        export_artifacts,
        excel_report,
    ],
    jobs=[monthly_job],
    schedules=[schedule_monthly_pipeline],
    sensors=[raw_files_uploaded_sensor],
    resources=resources,
)
```

#### 2.8 Resources (Config, DuckDB, Logger)

**File**: `src/dagster_project/dagster_project/resources/config_resource.py`

```python
"""
Configuration resource: wraps config_loader
"""
from dagster import ConfigurableResource
from typing import Optional
from pathlib import Path


class ConfigResource(ConfigurableResource):
    """Dagster resource for accessing pipeline config."""
    
    config_path: Optional[str] = None
    
    def _load_config(self) -> dict:
        """Load config from settings.xlsx or settings.yaml."""
        from src.config_loader import load_settings
        return load_settings()
    
    @property
    def current_month(self) -> str:
        """Get configured report month (YYYY-MM)."""
        config = self._load_config()
        return config.get("month", "")
    
    def get_raw_temp_path(self, month: str) -> str:
        """Get raw_temp directory for month."""
        config = self._load_config()
        return config["paths"]["raw_temp_root"]
    
    def to_dict(self) -> dict:
        """Return full config dict."""
        return self._load_config()
    
    @property
    def qad_settings(self) -> dict:
        """Get QAD downloader settings."""
        config = self._load_config()
        return config.get("qad_settings", {})
```

**File**: `src/dagster_project/dagster_project/resources/logger_resource.py`

```python
"""
Logger resource: structured logging
"""
from dagster import ConfigurableResource
import logging


class LoggerResource(ConfigurableResource):
    """Dagster resource for structured logging."""
    
    @staticmethod
    def get_logger(name: str) -> logging.Logger:
        """Get or create logger."""
        from src.utils import setup_logger
        return setup_logger(name)
```

#### 2.9 Running Dagster

```bash
# 1. Install Dagster
pip install dagster dagster-webserver

# 2. Start Dagster UI (development)
cd src/dagster_project
dagster dev

# 3. Trigger manually via UI
# Visit http://localhost:3000
# Click "Materialize" on monthly_reporting_pipeline job

# 4. Production daemon
dagster-daemon run --timeout 3600

# 5. Test schedule locally
dagster schedule list
dagster schedule wipe monthly_reporting_pipeline
```

---

## Phase 3: Polars Optimization (Weeks 9-10) — OPTIONAL

### Objective
Identify bottlenecks; use Polars for specific high-performance operations.

### Prerequisites
- Polars installed: `pip install polars`
- Phase 1 + 2 complete

### Implementation Points

#### 3.1 Profile Current Performance

```python
# Add to transform.py or sqlmesh runner
import time

stages = {
    "load_raw": 0,
    "sanitize": 0,
    "join_mappings": 0,
    "aggregate": 0,
    "export": 0
}

start = time.time()
# ... stage code ...
stages["join_mappings"] = time.time() - start

print("Performance Profile:")
for stage, duration in stages.items():
    print(f"  {stage}: {duration:.2f}s")
```

#### 3.2 Mapping Join Optimization (if > 5% of total time)

**File**: `src/sqlmesh_project/macros/enrich_with_polars.py` (new)

```python
"""
High-performance mapping enrichment using Polars
"""
import polars as pl
from pathlib import Path


def enrich_revenue_with_mappings_polars(
    raw_df: pl.DataFrame,
    snapshot_dir: Path,
    fx_rate: float = 1.35
) -> pl.DataFrame:
    """
    Join revenue with mappings using Polars (fast for large datasets).
    Use if mapping tables > 100K rows.
    """
    
    # Load mappings
    customer = pl.read_csv(snapshot_dir / "customer_mapping.csv")
    item = pl.read_csv(snapshot_dir / "item_mapping.csv")
    site = pl.read_csv(snapshot_dir / "site_mapping.csv")
    
    # Join
    result = (
        raw_df
        .join(customer, left_on="customer_code", right_on="customer_code", how="left")
        .join(item, left_on="item_code", right_on="item_code", how="left")
        .join(site, left_on="site_code", right_on="site_code", how="left")
        .with_columns([
            pl.col("revenue_amount").clip(min_value=0),
            (pl.col("revenue_amount") * pl.col("fx_rate").fill_null(fx_rate)).alias("revenue_reporting_currency")
        ])
    )
    
    return result
```

#### 3.3 Data Quality Profiling

**File**: `src/dagster_project/dagster_project/assets/profiling.py` (new)

```python
"""
Data profiling asset using Polars
"""
from dagster import asset, In
import polars as pl


@asset(
    group_name="observability",
    description="Profile data quality metrics",
    ins={
        "raw_files": In(dagster_type=dict)
    }
)
def data_quality_profile(context, config_resource, raw_files: dict) -> dict:
    """Generate data quality stats using Polars."""
    from pathlib import Path
    
    month = config_resource.current_month
    raw_dir = Path(config_resource.get_raw_temp_path(month)) / month.split("-")[0] / month.split("-")[1]
    
    profiles = {}
    
    for filename in ["revenue.xlsx", "order_backlog.xlsx", "gl_transactions.xlsx"]:
        path = raw_dir / filename
        if not path.exists():
            continue
        
        df = pl.read_excel(path)
        
        profiles[filename] = {
            "total_rows": df.height,
            "columns": df.columns,
            "null_counts": dict(zip(df.columns, df.null_count().row(0))),
            "numeric_stats": {
                col: {
                    "min": float(df[col].min()),
                    "max": float(df[col].max()),
                    "mean": float(df[col].mean()),
                }
                for col in df.select(pl.Numeric).columns
            }
        }
        
        context.log.info(f"Profile: {filename} → {df.height} rows")
    
    return profiles
```

---

## Validation & Testing

### Testing SQLMesh Models

```bash
# Run all tests
sqlmesh test

# Test specific model
sqlmesh test --match "*_revenue*"

# Verbose output
sqlmesh test --verbose
```

### Testing Dagster Assets

```bash
# Test single asset
pytest src/dagster_project/tests/test_assets.py::test_validation_report

# Test full job
pytest src/dagster_project/tests/test_job.py::test_monthly_pipeline
```

### Row Count Validation

```python
# Validate row counts match between old and new systems
old_count = get_row_count_old("curated_revenue")
new_count = get_row_count_new("curated_revenue")

assert old_count == new_count, f"Mismatch: {old_count} vs {new_count}"
```

---

## Rollback Plan

If issues arise during Phase 1/2 deployment:

1. **SQLMesh**: Keep `transform.py` in git; switch via import in `run.py`
   ```python
   USE_SQLMESH = os.getenv("USE_SQLMESH", "false").lower() == "true"
   if USE_SQLMESH:
       from src.run_sqlmesh import run_sqlmesh_transform as run_transform
   else:
       from src.transform import run_transform
   ```

2. **Dagster**: Deploy alongside CLI; use `USE_DAGSTER` env var to toggle

3. **Polars**: Separate module; disable with try/except

---

## Success Criteria

- ✅ SQLMesh models produce identical row counts to old transform.py
- ✅ All data tests pass (no NULL values, positive amounts, no duplicates)
- ✅ Dagster pipeline runs end-to-end without manual intervention
- ✅ Monthly schedule triggers automatically on 1st of month
- ✅ Failure alerts sent to Slack
- ✅ Transform time ≤ old system (or Polars optimization improves)

---

## Time Estimate

| Phase | Tasks | Weeks | Hours |
|-------|-------|-------|-------|
| 1: SQLMesh | Project setup, models, tests, integration | 4 | 40 |
| 2: Dagster | Assets, resources, jobs, schedule | 4 | 30 |
| 3: Polars | Profiling, optimization, profiling asset | 2 | 15 |
| **Total** | | **10** | **85** |

---

## Questions Before Starting?

- Do you want Slack alerts on failures?
- Should Polars optimization be done before or after Phase 2?
- Do you need rollback to old system quickly, or can we deprecate transform.py after Phase 1?

