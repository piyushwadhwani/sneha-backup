# Database Development Workflow

This document explains how to develop, verify, and promote SQL logic in this pipeline — specifically, the distinction between the development DuckDB database and the production SQLMesh database, and how to use them together.

---

## Why Two Databases?

SQLMesh models run as a batch: when you run `python src/run.py run`, all models are materialised in one pass. That is efficient for production runs but makes it hard to:

- Inspect raw and staging tables interactively
- Prototype new joins without touching the production DB
- Debug unexpected results without re-running the full pipeline
- Share a sandbox that does not interfere with the month's official output

The solution is to maintain a **development DuckDB database** as a persistent SQL sandbox. You load prepared data into it once, then query it freely in DBeaver or any SQL client without running the full pipeline.

---

## Database Locations and Purposes

### Development Database

```
data/dev/reporting_dev.duckdb
```

| Aspect | Detail |
|--------|--------|
| **Managed by** | You (manually) |
| **Lifetime** | Persistent across sessions; re-loaded when prepared data changes |
| **Contents** | Raw/staging tables, mapping lookups, expected CSV tables, debug views |
| **Primary use** | Interactive SQL exploration in DBeaver; prototyping joins |
| **Affects pipeline output?** | No — nothing in the pipeline reads from this file |

This database is your personal SQL scratchpad. It does not participate in any pipeline step. Load it once per month (after `prepare_data.py` has run) and query it as often as you like.

### Production Database (SQLMesh)

```
data/transform/YYYY/MM/sqlmesh.db
```

| Aspect | Detail |
|--------|--------|
| **Managed by** | SQLMesh (`src/run_sqlmesh.py`) |
| **Lifetime** | Recreated on every `python src/run.py run` |
| **Contents** | All SQLMesh-materialised model tables in the `reporting_automation` schema |
| **Primary use** | Official monthly transform; input for `export.py` |
| **Affects pipeline output?** | Yes — this is what the pipeline exports to curated files |

Do not edit this database manually. All changes to what it contains must go through SQLMesh model files (`src/sqlmesh_project/models/`).

---

## When to Use Each Database

| Situation | Use |
|-----------|-----|
| Prototyping a new join logic | `data/dev/reporting_dev.duckdb` |
| Checking why a row is unmapped | `data/dev/reporting_dev.duckdb` |
| Exploring raw/staging columns | `data/dev/reporting_dev.duckdb` |
| Verifying a mapping table looks correct | `data/dev/reporting_dev.duckdb` |
| Running the official monthly pipeline | `data/transform/YYYY/MM/sqlmesh.db` (via `run.py`) |
| Checking final curated row counts | `data/transform/YYYY/MM/sqlmesh.db` |
| Debugging a SQLMesh model output | `data/transform/YYYY/MM/sqlmesh.db` (after a run) |

---

## Setting Up the Development Database

After `prepare_data.py` has run for the target month, load the prepared Parquet files into the dev database. There is no automated script for this yet — it is a planned addition. For now, do it manually:

```python
import duckdb

con = duckdb.connect("data/dev/reporting_dev.duckdb")

# Load prepared Parquet files as tables
con.execute("""
    CREATE OR REPLACE TABLE stg_revenue AS
    SELECT * FROM read_parquet('data/prepared/2026/05/revenue.parquet')
""")

con.execute("""
    CREATE OR REPLACE TABLE stg_item_cost AS
    SELECT * FROM read_parquet('data/prepared/2026/05/item_cost.parquet')
""")

con.execute("""
    CREATE OR REPLACE TABLE map_customer AS
    SELECT * FROM read_parquet('data/prepared/2026/05/customer_mapping.parquet')
""")

# Add more tables as needed ...

con.close()
```

Alternatively, DuckDB can read Parquet files directly in queries without loading them into tables:

```sql
-- In DBeaver, query Parquet directly without loading
SELECT *
FROM read_parquet('data/prepared/2026/05/revenue.parquet')
LIMIT 100;
```

---

## Manually Verifying Joins in DBeaver

### Connect to the Dev Database

1. Open DBeaver
2. New Connection → DuckDB
3. Database file: `<repo root>/data/dev/reporting_dev.duckdb`
4. Test connection → OK

### Connect to the Production Database (read-only)

After a pipeline run you can also connect to the SQLMesh database in DBeaver to inspect what the models produced:

1. New Connection → DuckDB
2. Database file: `<repo root>/data/transform/2026/05/sqlmesh.db`
3. The `reporting_automation` schema contains all materialised model tables

### Typical Verification Queries

```sql
-- Check staging row counts
SELECT COUNT(*) FROM stg_revenue;
SELECT COUNT(*) FROM stg_item_cost;

-- Spot-check a join
SELECT r.*, c.customer_name
FROM stg_revenue r
LEFT JOIN map_customer c ON r.bill_to_customer = c.bill_to_code
WHERE c.customer_name IS NULL
LIMIT 20;

-- Check for unmapped rows
SELECT item_group_status, COUNT(*) AS cnt
FROM stg_revenue
GROUP BY item_group_status;

-- Compare to what SQLMesh produced
-- (connect to data/transform/2026/05/sqlmesh.db)
SELECT COUNT(*) FROM reporting_automation.curated_revenue;
```

### What to Verify Before Promoting SQL to SQLMesh

Before copying a SQL prototype into a SQLMesh model file, confirm:

- [ ] Row counts match expected numbers (compare to prior month or to raw file)
- [ ] No unexpected NULLs in key columns
- [ ] JOIN does not multiply or drop rows (check `COUNT(*)` before and after)
- [ ] Unmapped rows are handled intentionally (flagged, not silently dropped)
- [ ] FX conversion applied where needed
- [ ] Date filters applied correctly (rows outside the report month excluded)

---

## Moving SQL from DBeaver into SQLMesh Models

### The Workflow

```
1. Write SQL prototype in DBeaver against reporting_dev.duckdb
        │
        ▼
2. Verify the output looks correct (row counts, join coverage, spot checks)
        │
        ▼
3. Copy the SELECT logic into the appropriate model file
        │
        ▼
4. Wrap in SQLMesh MODEL header
        │
        ▼
5. Replace hard-coded paths with @PREPARED_DATA_DIR macro
        │
        ▼
6. Run python src/run.py run to materialise and verify
        │
        ▼
7. Compare SQLMesh output to your DBeaver prototype
```

### SQLMesh Model File Structure

Every model file in `src/sqlmesh_project/models/` must start with a `MODEL(...)` block:

```sql
MODEL (
  name reporting_automation.stg_my_new_table,
  kind FULL,
  dialect duckdb
);

SELECT
  column_a,
  column_b,
  CAST(amount AS DOUBLE) AS amount
FROM read_parquet(@PREPARED_DATA_DIR || '/my_file.parquet')
WHERE some_condition = true;
```

Key rules:
- `name` must be `reporting_automation.<model_name>` to match the schema SQLMesh writes to
- `kind FULL` means all rows are replaced on every run (the project default)
- Use `@PREPARED_DATA_DIR` (injected by `run_sqlmesh.py`) for all file paths — never hard-code absolute paths
- Stage tables (`stg_*`) should contain only type casts and null normalisation — no business logic
- Business joins belong in the mart layer (`mart_sqldb.sql` or a new intermediate model)

### Model Layers

| Layer | Folder | Naming | What goes here |
|-------|--------|--------|----------------|
| Staging | `models/staging/` | `stg_*.sql`, `map_*.sql` | Type casts, null normalisation, reads from Parquet |
| Intermediate | `models/intermediate/` | (future) | Complex multi-table joins, intermediate enrichments |
| Mart | `models/marts/` | `mart_*.sql`, `curated_*.sql` | Final business columns; what gets exported |

---

## Planned Future Addition: Dev DB Loader Script

A script to load the current month's prepared data into the dev database is planned but not yet implemented. When added it will live at:

```
src/load_dev_db.py
```

Usage (planned):
```bash
python src/load_dev_db.py --month 2026-05
```

This will register all prepared Parquet files as tables in `data/dev/reporting_dev.duckdb` so you can explore them immediately in DBeaver without any manual SQL.

---

## Common Mistakes

| Mistake | Why it's a problem |
|---------|--------------------|
| Editing `data/transform/YYYY/MM/sqlmesh.db` manually | SQLMesh overwrites it on the next run |
| Hard-coding file paths in a model SQL file | Breaks when the month changes or when run from a different machine |
| Putting business logic in staging models | Staging is a type-cast layer; logic in staging makes models harder to test and debug |
| Running `run.py run` to test a SQL change you haven't verified in DBeaver first | Wastes time; prototype and verify in the dev DB first |
| Querying the SQLMesh DB while a pipeline run is in progress | DuckDB only allows one writer at a time; the run will fail |
