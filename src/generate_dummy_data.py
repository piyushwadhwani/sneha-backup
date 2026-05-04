"""Generate dummy QAD and mapping files for 2024-12 and 2025-01."""
from __future__ import annotations

import random
import sys
from calendar import monthrange
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

# Allow running as  python src/generate_dummy_data.py  from the project root
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config_loader import load_settings  # noqa: E402

# ─────────────────────────────────────────────────────────────────────────────
# Seed
# ─────────────────────────────────────────────────────────────────────────────
random.seed(42)

# ─────────────────────────────────────────────────────────────────────────────
# Reference data
# ─────────────────────────────────────────────────────────────────────────────
CUSTOMER_CODES = [f"CUST{str(i).zfill(3)}" for i in range(1, 11)]
ITEM_CODES = [f"ITEM{str(i).zfill(3)}" for i in range(1, 9)]
SITE_CODES = ["SITE_CA", "SITE_TX", "SITE_ON", "SITE_BC"]
ACCOUNT_CODES = [f"GL-{1000 + i * 10}" for i in range(12)]
GL_DESCRIPTIONS = [
    "Revenue recognition",
    "COGS adjustment",
    "Payroll accrual",
    "Accounts receivable",
    "Depreciation",
    "Prepaid expense",
    "Intercompany transfer",
    "FX revaluation",
    "Bad debt expense",
    "Deferred revenue release",
]
JOURNAL_TYPES = ["AR", "AP", "JE", "CR"]
MONTHS = [("2024", "12"), ("2025", "01")]


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────
def _random_dates_in_month(year: int, month: int, n: int) -> list[date]:
    _, days = monthrange(year, month)
    return [date(year, month, random.randint(1, days)) for _ in range(n)]


def _last_day_of_month(year: int, month: int) -> date:
    _, days = monthrange(year, month)
    return date(year, month, days)


def _r2(value: float) -> float:
    return round(value, 2)


# ─────────────────────────────────────────────────────────────────────────────
# QAD file builders
# ─────────────────────────────────────────────────────────────────────────────
def _make_revenue(year: int, month: int) -> pd.DataFrame:
    yyyymm = f"{year}{str(month).zfill(2)}"
    return pd.DataFrame(
        {
            "date": _random_dates_in_month(year, month, 200),
            "customer_code": random.choices(CUSTOMER_CODES, k=200),
            "item_code": random.choices(ITEM_CODES, k=200),
            "site_code": random.choices(SITE_CODES, k=200),
            "revenue_amount": [_r2(random.uniform(500, 50000)) for _ in range(200)],
            "quantity": [random.randint(1, 100) for _ in range(200)],
            "currency": random.choices(["USD", "CAD"], weights=[0.8, 0.2], k=200),
            "order_number": [f"ORD-{yyyymm}-{str(i).zfill(4)}" for i in range(1, 201)],
        }
    )


def _make_order_backlog(year: int, month: int) -> pd.DataFrame:
    yyyymm = f"{year}{str(month).zfill(2)}"
    snapshot = _last_day_of_month(year, month)
    return pd.DataFrame(
        {
            "snapshot_date": [snapshot] * 80,
            "customer_code": random.choices(CUSTOMER_CODES, k=80),
            "item_code": random.choices(ITEM_CODES, k=80),
            "site_code": random.choices(SITE_CODES, k=80),
            "order_value": [_r2(random.uniform(1000, 100000)) for _ in range(80)],
            "quantity": [random.randint(1, 200) for _ in range(80)],
            "expected_ship_date": [
                snapshot + timedelta(days=random.randint(30, 180)) for _ in range(80)
            ],
            "order_number": [f"ORD-{yyyymm}-{str(i).zfill(4)}" for i in range(201, 281)],
        }
    )


def _make_gl_transactions(year: int, month: int) -> pd.DataFrame:
    yyyymm = f"{year}{str(month).zfill(2)}"
    debits: list[float] = []
    credits: list[float] = []
    for _ in range(300):
        amount = _r2(random.uniform(100, 50000))
        if random.random() < 0.5:
            debits.append(amount)
            credits.append(0.0)
        else:
            debits.append(0.0)
            credits.append(amount)
    return pd.DataFrame(
        {
            "date": _random_dates_in_month(year, month, 300),
            "account_code": random.choices(ACCOUNT_CODES, k=300),
            "description": random.choices(GL_DESCRIPTIONS, k=300),
            "debit": debits,
            "credit": credits,
            "reference": [f"JNL-{yyyymm}-{str(i).zfill(3)}" for i in range(1, 301)],
            "period": [yyyymm] * 300,
            "journal_type": random.choices(JOURNAL_TYPES, k=300),
        }
    )


# ─────────────────────────────────────────────────────────────────────────────
# Mapping file builders  (generated once)
# ─────────────────────────────────────────────────────────────────────────────
def _make_customer_mapping() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "customer_code": CUSTOMER_CODES,
            "customer_name": [
                "Orion Dynamics Ltd",
                "Summit Financial Group",
                "Crestline Manufacturing",
                "Apex Global Solutions",
                "Northgate Industries",
                "Silverleaf Technologies",
                "Blue Ridge Enterprises",
                "Harbour Point Trading",
                "Meridian Health Systems",
                "Cascade Data Services",
            ],
            "region": (["North America"] * 7) + (["EMEA"] * 2) + ["APAC"],
            "segment": (["Enterprise"] * 4) + (["Mid-Market"] * 4) + (["SMB"] * 2),
            "sales_rep": [
                "Sarah Mitchell",
                "James Thornton",
                "Priya Sharma",
                "Daniel Kowalski",
                "Emma Beaumont",
                "Carlos Rivera",
                "Lena Fischer",
                "Marcus Webb",
                "Amara Osei",
                "Tyler Nguyen",
            ],
            "active": [True] * 9 + [False],
        }
    )


def _make_account_mapping() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "account_code": ACCOUNT_CODES,
            "account_name": [
                "Product Revenue",
                "Service Revenue",
                "Subscription Revenue",
                "Cost of Goods Sold",
                "Direct Labour Cost",
                "Manufacturing Overhead",
                "Sales & Marketing",
                "General & Administrative",
                "Research & Development",
                "IT & Infrastructure",
                "Accounts Receivable",
                "Prepaid Assets",
            ],
            "category": (
                ["Revenue"] * 3 + ["COGS"] * 3 + ["OpEx"] * 4 + ["Balance Sheet"] * 2
            ),
            "subcategory": [
                "Product",
                "Professional Services",
                "SaaS",
                "Direct COGS",
                "Labour",
                "Overhead",
                "Sales",
                "G&A",
                "R&D",
                "Technology",
                "Current Asset",
                "Current Asset",
            ],
            "reporting_line": [
                "Gross Revenue",
                "Gross Revenue",
                "Gross Revenue",
                "COGS",
                "COGS",
                "COGS",
                "Operating Expenses",
                "Operating Expenses",
                "Operating Expenses",
                "Operating Expenses",
                "Balance Sheet",
                "Balance Sheet",
            ],
            "active": [True] * 12,
        }
    )


def _make_item_mapping() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "item_code": ITEM_CODES,
            "item_name": [
                "ProServer X1",
                "EdgeSwitch 24-Port",
                "DataRack 42U",
                "CloudSync Pro",
                "SecureVault Suite",
                "Analytics Platform",
                "Implementation Services",
                "Managed Support",
            ],
            "product_family": (["Hardware"] * 3) + (["Software"] * 3) + (["Services"] * 2),
            "product_line": [
                "Enterprise Hardware",
                "Networking",
                "Infrastructure",
                "Cloud Solutions",
                "Security",
                "Business Intelligence",
                "Professional Services",
                "Managed Services",
            ],
            "unit_of_measure": ["EA", "EA", "EA", "LIC", "LIC", "LIC", "HR", "HR"],
            "standard_cost": [_r2(random.uniform(50, 5000)) for _ in range(8)],
        }
    )


def _make_site_mapping() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "site_code": ["SITE_CA", "SITE_TX", "SITE_ON", "SITE_BC"],
            "site_name": [
                "Los Angeles Warehouse",
                "Dallas Distribution",
                "Toronto Office",
                "Vancouver Hub",
            ],
            "region": ["West", "Central", "Canada", "Canada"],
            "country": ["USA", "USA", "Canada", "Canada"],
            "currency": ["USD", "USD", "CAD", "CAD"],
        }
    )


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────
def main() -> None:
    config = load_settings()
    paths = config["paths"]

    raw_temp_root = Path(paths["raw_temp_root"])
    mapping_customer = Path(paths["customer_mapping"])
    mapping_account = Path(paths["account_mapping"])
    mapping_item = Path(paths["item_mapping"])
    mapping_site = Path(paths["site_mapping"])

    summary: list[tuple[str, str, int]] = []

    # ── QAD files — one set per month ─────────────────────────────────────
    for year_str, month_str in MONTHS:
        year, month = int(year_str), int(month_str)
        month_dir = raw_temp_root / year_str / month_str
        month_dir.mkdir(parents=True, exist_ok=True)

        qad_files: dict[str, pd.DataFrame] = {
            paths["revenue_filename"]: _make_revenue(year, month),
            paths["backlog_filename"]: _make_order_backlog(year, month),
            paths["gl_filename"]: _make_gl_transactions(year, month),
        }

        for filename, df in qad_files.items():
            dest = month_dir / filename
            df.to_excel(dest, index=False)
            summary.append((filename, str(dest), len(df)))

    # ── Mapping files — generated once ────────────────────────────────────
    mapping_pairs: list[tuple[Path, pd.DataFrame]] = [
        (mapping_customer, _make_customer_mapping()),
        (mapping_account, _make_account_mapping()),
        (mapping_item, _make_item_mapping()),
        (mapping_site, _make_site_mapping()),
    ]
    for dest_path, df in mapping_pairs:
        dest_path = Path(dest_path)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        df.to_excel(dest_path, index=False)
        summary.append((dest_path.name, str(dest_path), len(df)))

    # ── Print summary table ───────────────────────────────────────────────
    col_file = max(len(r[0]) for r in summary)
    col_loc = max(len(r[1]) for r in summary)
    hdr_rows = "Rows"

    header = f"{'File':<{col_file}}  {'Location':<{col_loc}}  {hdr_rows:>4}"
    divider = "-" * len(header)
    print()
    print(divider)
    print(header)
    print(divider)
    for fname, loc, rows in summary:
        print(f"{fname:<{col_file}}  {loc:<{col_loc}}  {rows:>4}")
    print(divider)
    print()
    print("Next step: open the launcher and choose option 1 (Promote).")


if __name__ == "__main__":
    main()