from __future__ import annotations

import os
import subprocess
import sys
import venv
from pathlib import Path


ROOT = Path(__file__).resolve().parent
VENV_DIR = ROOT / ".venv"
REQUIREMENTS_FILE = ROOT / "requirements.txt"
SETTINGS_FILE = ROOT / "config" / "settings.xlsx"
MIN_PYTHON = (3, 10)
CREATE_SETTINGS_FLAG = "--create-settings-only"


def get_venv_python() -> Path:
    if os.name == "nt":
        return VENV_DIR / "Scripts" / "python.exe"
    return VENV_DIR / "bin" / "python"


def ensure_python_version() -> None:
    if sys.version_info >= MIN_PYTHON:
        return

    required = ".".join(str(part) for part in MIN_PYTHON)
    current = ".".join(str(part) for part in sys.version_info[:3])
    print(
        f"Python {required}+ is required to bootstrap this project. "
        f"You are running Python {current}."
    )
    raise SystemExit(1)


def ensure_virtual_environment() -> Path:
    venv_python = get_venv_python()
    if venv_python.exists():
        return venv_python

    print("Creating virtual environment in .venv ...")
    builder = venv.EnvBuilder(with_pip=True)
    builder.create(VENV_DIR)
    return venv_python


def install_requirements(venv_python: Path) -> None:
    if not REQUIREMENTS_FILE.exists():
        print("requirements.txt was not found at the project root.")
        raise SystemExit(1)

    print("Installing Python packages into .venv ...")
    subprocess.check_call([str(venv_python), "-m", "pip", "install", "--upgrade", "pip"])
    subprocess.check_call([str(venv_python), "-m", "pip", "install", "-r", str(REQUIREMENTS_FILE)])


def create_settings_excel(settings_path: Path | None = None) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment

    settings_path = settings_path or SETTINGS_FILE
    settings_path.parent.mkdir(parents=True, exist_ok=True)

    workbook = Workbook()
    header_fill = PatternFill(fill_type="solid", fgColor="DEEAF1")
    header_font = Font(bold=True)
    top_alignment = Alignment(vertical="top", wrap_text=True)

    def style_header(worksheet, cells: list[str]) -> None:
        for cell_ref in cells:
            cell = worksheet[cell_ref]
            cell.font = header_font
            cell.fill = header_fill

    run_settings = workbook.active
    run_settings.title = "Run Settings"
    run_settings["A1"] = "Setting"
    run_settings["B1"] = "Value"
    style_header(run_settings, ["A1", "B1"])
    run_settings["A3"] = "Report Month"
    run_settings["B3"] = "2025-01"
    run_settings["C3"] = "Format: YYYY-MM"
    run_settings["A4"] = "Report Title"
    run_settings["B4"] = "Monthly Financial Report"
    run_settings["A5"] = "Company Name"
    run_settings["B5"] = "Acme Corp"
    run_settings["A6"] = "Run Version"
    run_settings["B6"] = "auto"
    run_settings["C6"] = "auto increments from last run"
    run_settings["A7"] = "Template Version"
    run_settings["B7"] = 1
    run_settings["A8"] = "FX Rate (non-reporting)"
    run_settings["B8"] = 1.35
    run_settings["C8"] = "Multiplier for revenue when transaction currency differs from reporting currency"
    run_settings["A9"] = "Excel Data Sheet"
    run_settings["B9"] = "Sheet1"
    run_settings["C9"] = "Sheet name in raw Excel files (revenue, backlog, GL, mappings)"
    run_settings.column_dimensions["A"].width = 24
    run_settings.column_dimensions["B"].width = 30
    run_settings.column_dimensions["C"].width = 60

    file_locations = workbook.create_sheet("File Locations")
    file_locations["A1"] = "Setting"
    file_locations["B1"] = "Value"
    style_header(file_locations, ["A1", "B1"])
    file_location_rows = [
        (3, "Raw Temp Folder", "data/raw_temp"),
        (4, "Raw Data Folder", "data/raw"),
        (5, "QAD Revenue Filename", "revenue.xlsx"),
        (6, "QAD Backlog Filename", "order_backlog.xlsx"),
        (7, "QAD GL Filename", "gl_transactions.xlsx"),
        (8, "Customer Mapping", "mappings/current/customer_mapping.xlsx"),
        (9, "Account Mapping", "mappings/current/account_mapping.xlsx"),
        (10, "Item Mapping", "mappings/current/item_mapping.xlsx"),
        (11, "Site Mapping", "mappings/current/site_mapping.xlsx"),
        (12, "Output Folder", "output"),
        (13, "Curated Data Folder", "data/curated"),
        (14, "Finalized Data Folder", "data/finalized"),
        (15, "YTD Start Month", "2025-01"),
    ]
    for row_number, label, value in file_location_rows:
        file_locations[f"A{row_number}"] = label
        file_locations[f"B{row_number}"] = value
    file_locations["A17"] = (
        "Raw Temp = where QAD files are downloaded. Use menu option 1 to download and "
        "option 2 to promote them to Raw Data before running the pipeline."
    )
    file_locations["A17"].alignment = top_alignment
    file_locations.column_dimensions["A"].width = 28
    file_locations.column_dimensions["B"].width = 42

    thresholds = workbook.create_sheet("Validation Thresholds")
    thresholds["A1"] = "Setting"
    thresholds["B1"] = "Value"
    style_header(thresholds, ["A1", "B1"])
    threshold_rows = [
        (3, "Minimum Revenue Rows", 50),
        (4, "Minimum Backlog Rows", 10),
        (5, "Minimum GL Rows", 100),
        (6, "Revenue Delta Warning %", 0.5),
    ]
    for row_number, label, value in threshold_rows:
        thresholds[f"A{row_number}"] = label
        thresholds[f"B{row_number}"] = value
    thresholds.column_dimensions["A"].width = 28
    thresholds.column_dimensions["B"].width = 18

    cumulative = workbook.create_sheet("Cumulative Datasets")
    cumulative["A1"] = "Table Name"
    cumulative["B1"] = "Cumulative?"
    cumulative["C1"] = "YTD Start Month"
    cumulative["D1"] = "Notes"
    style_header(cumulative, ["A1", "B1", "C1", "D1"])
    cumulative_rows = [
        (3, "revenue", "Yes", "2025-01", "Revenue year-to-date"),
        (4, "order_backlog", "No", "", "Point-in-time snapshot only"),
        (5, "gl_transactions", "Yes", "2025-01", "GL year-to-date"),
    ]
    for row_number, table_name, enabled, start_month, notes in cumulative_rows:
        cumulative[f"A{row_number}"] = table_name
        cumulative[f"B{row_number}"] = enabled
        cumulative[f"C{row_number}"] = start_month
        cumulative[f"D{row_number}"] = notes
    cumulative["A7"] = (
        "Cumulative = Yes means this table unions all finalized prior months with the\n"
        "current month on every pipeline run. YTD Start Month = first month to include."
    )
    cumulative["A7"].alignment = top_alignment
    cumulative.column_dimensions["A"].width = 22
    cumulative.column_dimensions["B"].width = 14
    cumulative.column_dimensions["C"].width = 18
    cumulative.column_dimensions["D"].width = 32

    download_sources = workbook.create_sheet("Download Sources")
    download_sources["A1"] = "File"
    download_sources["B1"] = "Setting"
    download_sources["C1"] = "Value"
    download_sources["D1"] = "Notes"
    style_header(download_sources, ["A1", "B1", "C1", "D1"])

    source_rows = [
        (3, "revenue", "source_type", "manual", "Options: manual, qad_playwright, sftp, http, sharepoint, network_folder, email"),
        (4, "revenue", "enabled", "false", "Set to true to enable auto-download"),
        (5, "revenue", "host", "", "Server hostname or URL"),
        (6, "revenue", "port", "", "Port number (22 for SFTP, 443 for HTTPS)"),
        (7, "revenue", "username", "", "Login username"),
        (8, "revenue", "password_env", "", "Name of environment variable holding password (never store password here)"),
        (9, "revenue", "remote_path", "", "Full path to file on remote system, or folder path"),
        (10, "revenue", "filename_pattern", "", "Filename or glob pattern e.g. revenue_*.xlsx"),
        (11, "revenue", "timeout_seconds", "120", "Connection/download timeout"),
        (13, "order_backlog", "source_type", "manual", "Options: manual, qad_playwright, sftp, http, sharepoint, network_folder, email"),
        (14, "order_backlog", "enabled", "false", "Set to true to enable auto-download"),
        (15, "order_backlog", "host", "", "Server hostname or URL"),
        (16, "order_backlog", "port", "", "Port number (22 for SFTP, 443 for HTTPS)"),
        (17, "order_backlog", "username", "", "Login username"),
        (18, "order_backlog", "password_env", "", "Name of environment variable holding password (never store password here)"),
        (19, "order_backlog", "remote_path", "", "Full path to file on remote system, or folder path"),
        (20, "order_backlog", "filename_pattern", "", "Filename or glob pattern e.g. order_backlog_*.xlsx"),
        (21, "order_backlog", "timeout_seconds", "120", "Connection/download timeout"),
        (23, "gl_transactions", "source_type", "manual", "Options: manual, qad_playwright, sftp, http, sharepoint, network_folder, email"),
        (24, "gl_transactions", "enabled", "false", "Set to true to enable auto-download"),
        (25, "gl_transactions", "host", "", "Server hostname or URL"),
        (26, "gl_transactions", "port", "", "Port number (22 for SFTP, 443 for HTTPS)"),
        (27, "gl_transactions", "username", "", "Login username"),
        (28, "gl_transactions", "password_env", "", "Name of environment variable holding password (never store password here)"),
        (29, "gl_transactions", "remote_path", "", "Full path to file on remote system, or folder path"),
        (30, "gl_transactions", "filename_pattern", "", "Filename or glob pattern e.g. gl_transactions_*.xlsx"),
        (31, "gl_transactions", "timeout_seconds", "120", "Connection/download timeout"),
    ]

    for row_number, file_name, setting, value, notes in source_rows:
        download_sources[f"A{row_number}"] = file_name
        download_sources[f"B{row_number}"] = setting
        download_sources[f"C{row_number}"] = value
        download_sources[f"D{row_number}"] = notes

    download_sources["A33"] = (
        "SECURITY NOTE: Never enter passwords directly in this sheet.\n"
        "Use the 'password_env' setting to name an environment variable\n"
        "that holds the password. Example: set REVENUE_SFTP_PASS=mypassword\n"
        "in your system environment, then set password_env to REVENUE_SFTP_PASS."
    )
    download_sources["A33"].alignment = top_alignment
    download_sources["A33"].font = Font(italic=True)
    download_sources["A35"] = (
        "source_type options:\n"
        "manual         = No auto-download. Place files in raw_temp manually.\n"
        "qad_playwright = Download from QAD web UI using Playwright automation (stub).\n"
        "sftp           = Download via SFTP/SSH (requires host, port, username, password_env, remote_path)\n"
        "http           = Download via HTTP GET or REST API (requires host, remote_path)\n"
        "sharepoint     = Download from SharePoint Online (requires host, username, password_env, remote_path)\n"
        "network_folder = Copy from a mapped network drive or local folder (requires remote_path only)\n"
        "email          = Download from email attachment (requires host, username, password_env, filename_pattern)"
    )
    download_sources["A35"].alignment = top_alignment
    download_sources.column_dimensions["A"].width = 20
    download_sources.column_dimensions["B"].width = 20
    download_sources.column_dimensions["C"].width = 28
    download_sources.column_dimensions["D"].width = 76

    instructions = workbook.create_sheet("Instructions")
    instructions.sheet_view.showGridLines = False
    instructions.sheet_view.zoomScale = 120
    instructions["A1"] = (
        "HOW TO USE THIS PIPELINE\n\n"
        "FIRST-TIME SETUP:\n"
        "  1. Run: python bootstrap.py\n"
        "  2. Run: python src/generate_dummy_data.py\n"
        "  3. Double-click launch.bat (Windows) or launch.sh (Mac/Linux)\n\n"
        "EVERY MONTH:\n"
        "  1. Set Report Month in Run Settings sheet (e.g. 2025-02). Save and close.\n"
        "  2. Configure Download Sources sheet (or copy files manually)\n"
        "  3. Double-click the launcher and choose:\n"
        "     Option 1 - Download raw data\n"
        "     Option 2 - Promote raw data\n"
        "     Option 3 - Run full pipeline\n\n"
        "MID-MONTH REFRESH (new QAD download):\n"
        "  1. Download/replace QAD files into data/raw_temp/YYYY/MM/\n"
        "  2. Launcher -> Option 2 (Promote) -> Option 3 (Run)\n"
        "  Each run creates a new version (v1, v2...). Old versions are kept.\n\n"
        "END OF MONTH (after report is approved):\n"
        "  1. Launcher -> Option 4 (Finalize this month)\n"
        "  This locks the month permanently so future months include it in YTD totals."
    )
    instructions["A1"].alignment = top_alignment
    instructions.column_dimensions["A"].width = 88
    instructions.row_dimensions[1].height = 280

    workbook.save(settings_path)
    return settings_path


def ensure_settings_file(venv_python: Path) -> None:
    if SETTINGS_FILE.exists():
        print("config/settings.xlsx already exists; leaving it in place.")
        return

    print("Creating config/settings.xlsx ...")
    subprocess.check_call([str(venv_python), str(ROOT / "bootstrap.py"), CREATE_SETTINGS_FLAG], cwd=ROOT)


def print_success_message() -> None:
    print("Bootstrap completed successfully.")
    print("Next steps:")
    print("1. Run: python src/generate_dummy_data.py")
    print("2. Double-click launch.bat (Windows) or launch.sh (Mac/Linux)")


def main(argv: list[str] | None = None) -> int:
    argv = argv or sys.argv[1:]
    ensure_python_version()

    if CREATE_SETTINGS_FLAG in argv:
        create_settings_excel()
        print(f"Created {SETTINGS_FILE.relative_to(ROOT)}")
        return 0

    venv_python = ensure_virtual_environment()
    install_requirements(venv_python)
    ensure_settings_file(venv_python)
    print_success_message()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())