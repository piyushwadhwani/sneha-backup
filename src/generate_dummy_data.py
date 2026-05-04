from __future__ import annotations

from pathlib import Path

import pandas as pd
from faker import Faker

from config_loader import load_settings


fake = Faker()


def _write_excel(path: Path, dataframe: pd.DataFrame, sheet_name: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        dataframe.to_excel(writer, index=False, sheet_name=sheet_name)


def main() -> int:
    config = load_settings()
    paths = config["paths"]

    raw_temp_dir = Path(paths["raw_temp_month_dir"])
    mapping_dir = Path("mappings/current")
    raw_temp_dir.mkdir(parents=True, exist_ok=True)
    mapping_dir.mkdir(parents=True, exist_ok=True)

    revenue_rows = []
    for index in range(60):
        revenue_rows.append(
            {
                "invoice_id": f"INV-{1000 + index}",
                "customer_id": f"CUST-{(index % 10) + 1:03d}",
                "customer_name": fake.company(),
                "item_id": f"ITEM-{(index % 8) + 1:03d}",
                "site_id": f"SITE-{(index % 3) + 1:03d}",
                "amount": round(1500 + (index * 37.5), 2),
            }
        )

    backlog_rows = []
    for index in range(15):
        backlog_rows.append(
            {
                "order_id": f"ORD-{500 + index}",
                "customer_id": f"CUST-{(index % 10) + 1:03d}",
                "open_amount": round(2200 + (index * 52.0), 2),
                "expected_ship_date": f"{config['month']}-15",
            }
        )

    gl_rows = []
    for index in range(120):
        gl_rows.append(
            {
                "transaction_id": f"GL-{2000 + index}",
                "account_id": f"ACCT-{(index % 12) + 1:03d}",
                "description": fake.bs().title(),
                "debit": round(300 + (index * 4.5), 2),
                "credit": round(120 + (index * 2.25), 2),
            }
        )

    mapping_frames = {
        "customer_mapping.xlsx": pd.DataFrame(
            {
                "customer_id": [f"CUST-{index:03d}" for index in range(1, 11)],
                "customer_segment": ["Direct", "Channel"] * 5,
            }
        ),
        "account_mapping.xlsx": pd.DataFrame(
            {
                "account_id": [f"ACCT-{index:03d}" for index in range(1, 13)],
                "account_group": ["Revenue"] * 6 + ["Expense"] * 6,
            }
        ),
        "item_mapping.xlsx": pd.DataFrame(
            {
                "item_id": [f"ITEM-{index:03d}" for index in range(1, 9)],
                "item_family": ["Hardware", "Software"] * 4,
            }
        ),
        "site_mapping.xlsx": pd.DataFrame(
            {
                "site_id": [f"SITE-{index:03d}" for index in range(1, 4)],
                "region": ["North", "South", "West"],
            }
        ),
    }

    _write_excel(raw_temp_dir / paths["revenue_filename"], pd.DataFrame(revenue_rows), "Revenue")
    _write_excel(raw_temp_dir / paths["backlog_filename"], pd.DataFrame(backlog_rows), "Backlog")
    _write_excel(raw_temp_dir / paths["gl_filename"], pd.DataFrame(gl_rows), "GL")

    for file_name, dataframe in mapping_frames.items():
        _write_excel(mapping_dir / file_name, dataframe, "Mapping")

    print(f"Created dummy QAD files in {raw_temp_dir}")
    print(f"Created current mapping files in {mapping_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())