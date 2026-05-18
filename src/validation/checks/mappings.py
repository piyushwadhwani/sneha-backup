"""Mapping completeness — dim_* tables must have open SCD rows.

These checks are `drillable=False`: the "failing rows" concept doesn't apply
to "an empty dim table". The framework still computes the count and surfaces
the textual detail; the UI hides the drill panel for these.
"""
from __future__ import annotations

from src.validation.framework import ValidationCheck


# The failing-rows SQL here returns one row per dim_* table that has zero
# open SCD rows. We synthesize it with a UNION ALL so the framework's
# COUNT(*) wrapper still works.
_OPEN_DIMS_EMPTY_SQL = """
SELECT *
  FROM (
    SELECT 'dim_customer_mapping'   AS dim_name, (SELECT COUNT(*) FROM dim_customer_mapping   WHERE valid_to_period IS NULL) AS open_rows
    UNION ALL
    SELECT 'dim_item_mapping',       (SELECT COUNT(*) FROM dim_item_mapping       WHERE valid_to_period IS NULL)
    UNION ALL
    SELECT 'dim_account_mapping',    (SELECT COUNT(*) FROM dim_account_mapping    WHERE valid_to_period IS NULL)
    UNION ALL
    SELECT 'dim_item_group_mapping', (SELECT COUNT(*) FROM dim_item_group_mapping WHERE valid_to_period IS NULL)
    UNION ALL
    SELECT 'dim_cust_type_mapping',  (SELECT COUNT(*) FROM dim_cust_type_mapping  WHERE valid_to_period IS NULL)
    UNION ALL
    SELECT 'dim_billto_exclude',     (SELECT COUNT(*) FROM dim_billto_exclude     WHERE valid_to_period IS NULL)
    UNION ALL
    SELECT 'dim_item_cost',          (SELECT COUNT(*) FROM dim_item_cost          WHERE valid_to_period IS NULL)
  ) d
 WHERE open_rows = 0
"""


CHECKS = [
    ValidationCheck(
        id="mapping_completeness",
        label="Mapping completeness",
        failing_rows_sql=_OPEN_DIMS_EMPTY_SQL,
        params=lambda p: [],
        classify=lambda n: "PASS" if n == 0 else "FAIL",
        detail_template="{n:,} dim_* tables have no open SCD rows",
        drill_columns=["dim_name", "open_rows"],
        # Drillable=True so users can see which dim is empty.
        drillable=True,
    ),
]
