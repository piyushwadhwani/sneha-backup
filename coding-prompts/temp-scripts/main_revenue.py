from __future__ import annotations

import argparse
import json
import shutil
import traceback
from datetime import datetime
from pathlib import Path
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError  

from qad_downloader.browser import connect_cdp, launch_persistent_context
from qad_downloader.config import load_settings
from qad_downloader.workflow import load_workflow
from playwright.sync_api import Page , expect , Locator
from typing import List, Dict

from typing import Tuple

password = "Financefeb#2026"
qad_urls = {
    "item_site_cost": "https://hsio.qad.com/clouderp/#/view/qraview/hybridbrowse?viewMetaUri=urn:view:meta:com.qad.erp.costing.itemSiteCosts"
    
}




domain_revenue = {
    "HSIOCFC, 7177":   {"cost_set": "7177-STD", "cost_set_type": "GL", "filename_prefix": "HSIOCFC_REVENUE"},
    "HSIOCHN, 7045":   {"cost_set": "7045-STD", "cost_set_type": "GL", "filename_prefix": "HSIOCHN_REVENUE"},
    "HSIOIN, BU7136":  {"cost_set": "Standard", "cost_set_type": "GL", "filename_prefix": "HSIOIN_REVENUE"},
    "HSIOVTNM, U7199": {"cost_set": "Standard", "cost_set_type": "GL", "filename_prefix": "HSIOVTNM_REVENUE"},
}


def wait_for_stable_rows(page, selector, timeout=20000):
    import time
    start = time.time()
    last_count = -1

    while time.time() - start < timeout / 1000:
        count = page.locator(selector).count()
        if count == last_count and count > 0:
            return
        last_count = count
        time.sleep(0.5)

    raise TimeoutError("Rows did not stabilize")



def wait_qad_shell_ready(page):
    page.locator(".k-loading-mask, .q-loading, .q-busy-indicator").wait_for(
        state="hidden", timeout=30000
    )

    page.locator("#workspaceListDropdown").wait_for(
        state="visible", timeout=30000
    )


def close_inbox_if_open(page):
    try:
        inbox_dialog = page.locator("#inboxDialog")
        if inbox_dialog.is_visible(timeout=1000):
            page.keyboard.press("Escape")
            inbox_dialog.wait_for(state="hidden", timeout=5000)
    except Exception:
        pass

from playwright.sync_api import Page, TimeoutError as PlaywrightTimeoutError


def go_to_domain(page: Page, domain_name: str) -> None:
    close_inbox_if_open(page)
    wait_qad_shell_ready(page)

    dropdown_input = page.locator("#workspaceListDropdown .k-input")

    current_domain = dropdown_input.inner_text(timeout=10000).strip()
    if current_domain == domain_name:
        print(f"Already in domain: {domain_name}")
        return

    print(f"Switching domain: {current_domain} -> {domain_name}")

    for attempt in range(1, 4):
        try:
            print(f"Domain select attempt {attempt}")

            dropdown_input.click(timeout=10000)

            option = page.get_by_role("option", name=domain_name, exact=True)
            option.wait_for(state="visible", timeout=10000)
            option.click(timeout=10000)

            break

        except Exception as e:
            print(f"Domain selection attempt {attempt} failed: {e}")
            page.keyboard.press("Escape")
            page.wait_for_timeout(700)

    else:
        raise Exception(f"Failed to select domain: {domain_name}")

    confirm_btn = page.locator("#qModalDialogConfirm")

    try:
        confirm_btn.wait_for(state="visible", timeout=8000)
        confirm_btn.click(timeout=10000)
    except PlaywrightTimeoutError:
        pass

    dropdown_input.filter(has_text=domain_name).wait_for(
        state="visible",
        timeout=60000,
    )

    wait_qad_shell_ready(page)
    print(f"Switched to domain: {domain_name}")

    # wait for selection to reflect
    dropdown_input.filter(has_text=domain_name).wait_for(timeout=60000)

    print(f"Switched to {domain_name}")

    # Handle confirmation popup if it appears
    confirm_btn = page.locator("#qModalDialogConfirm")
    try:
        confirm_btn.wait_for(state="visible", timeout=8000)

        with page.expect_navigation(wait_until="domcontentloaded", timeout=60000):
            confirm_btn.click()

    except Exception:
        # Some domain switches don't trigger full navigation
        pass

    # Wait for domain to actually switch
    page.locator("#workspaceListDropdown .k-input").filter(
        has_text=domain_name
    ).wait_for(state="visible", timeout=60000)

    wait_qad_shell_ready(page)

    print(f"Switched to domain: {domain_name}")

# def go_to_domain_native(page, domain_name: str):
#     close_inbox_if_open(page)
#     wait_qad_shell_ready(page)

#     current_domain = page.locator("#workspaceListDropdown .k-input").inner_text(timeout=10000).strip()

#     if current_domain == domain_name:
#         print(f"Already in domain: {domain_name}")
#         return

#     print(f"Switching domain: {current_domain} -> {domain_name}")

#     page.locator("#workspaceListDropdown").click()

#     listbox = page.locator("#workspaceList_listbox")
#     listbox.wait_for(state="visible", timeout=15000)

#     option = listbox.locator("li").filter(has_text=domain_name).first
#     option.wait_for(state="attached", timeout=15000)

#     # Use JS click to bypass Kendo animation/virtual-scroll visibility issues.
#     # force=True on a closed listbox still raises "not visible"; evaluate does not.
#     try:
#         option.scroll_into_view_if_needed(timeout=3000)
#     except Exception:
#         pass
#     option.evaluate("el => el.click()")

#     confirm_btn = page.locator("#qModalDialogConfirm")

#     try:
#         confirm_btn.wait_for(state="visible", timeout=8000)

#         with page.expect_navigation(wait_until="domcontentloaded", timeout=60000):
#             confirm_btn.click()

#     except PlaywrightTimeoutError:
#         # Some QAD domain switches update SPA state without full navigation
#         pass
#     except Exception:
#         pass

#     page.locator("#workspaceListDropdown .k-input").filter(
#         has_text=domain_name
#     ).wait_for(state="visible", timeout=60000)

#     wait_qad_shell_ready(page)
#     print(f"Switched to domain: {domain_name}")

AUTH_PATH = Path("auth.json")

def load_auth(context) -> bool:
    """Inject saved cookies into the context. Returns True if cookies were loaded."""
    if not AUTH_PATH.exists():
        return False
    try:
        state = json.loads(AUTH_PATH.read_text())
        cookies = state.get("cookies", [])
        if cookies:
            context.add_cookies(cookies)
            print(f"Loaded {len(cookies)} cookies from {AUTH_PATH}")
            return True
    except Exception as e:
        print(f"Could not load {AUTH_PATH}: {e}")
    return False

def save_auth(context) -> None:
    """Persist current session cookies (including session-only) to auth.json."""
    context.storage_state(path=str(AUTH_PATH))
    print(f"Auth saved to {AUTH_PATH}")

def is_logged_in(page) -> bool:
    """Check if the user is already logged in by looking for the login button."""
    try:
        page.locator("#logInBtnHSIO_Prod_SAML").wait_for(state="visible", timeout=10000)
        return False  # login button is visible → not logged in
    except Exception:
        return True   # login button not found → already logged in

def do_login(page):
    login_btn = page.locator("#logInBtnHSIO_Prod_SAML")
    login_btn.wait_for(state="visible")
    login_btn.click()

def enter_microsoft_password(page, password: str):
    password_input = page.locator("#i0118")
    password_input.wait_for(state="visible", timeout=30000)
    password_input.fill(password)

    sign_in_btn = page.locator("#idSIButton9")
    sign_in_btn.wait_for(state="visible", timeout=10000)
    sign_in_btn.click()

    # Handle "Stay signed in?" prompt from Microsoft
    try:
        stay_signed_in_btn = page.locator("#idSIButton9")
        stay_signed_in_btn.wait_for(state="visible", timeout=8000)
        stay_signed_in_btn.click()
    except Exception:
        pass

def get_run_id() -> str:
    return datetime.now().strftime("%Y%m%d%H%M")

def open_inbox(page):
    page.locator("#inboxButton").wait_for(state="visible", timeout=10000)

    # #inboxButton is a toggle — only click it if the dialog is not already open
    inbox_dialog = page.locator("#inboxDialog")
    if not inbox_dialog.is_visible():
        page.locator("#inboxButton").click()
        inbox_dialog.wait_for(state="visible", timeout=10000)

    # Switch to Notifications tab — inbox defaults to Tasks on first open
    notifications_tab = page.locator("#inboxTab li").filter(has_text="Notifications")
    notifications_tab.wait_for(state="visible", timeout=5000)
    notifications_tab.click()
    page.locator("#notificationsPane").wait_for(state="visible", timeout=5000)
    print("Inbox opened on Notifications tab")

def poll_inbox_for_download(
    page,
    filename,
    output_dir: Path,
    poll_interval_sec: int = 30,
    max_minutes: int = 10,
) -> Path:
    import time

    print(f"Polling inbox for file matching: {filename}")
    output_dir.mkdir(parents=True, exist_ok=True)

    deadline = time.time() + max_minutes * 60
    attempt = 0

    while time.time() < deadline:
        if attempt > 0:
            page.locator("#inboxRefresh").click()
            page.wait_for_timeout(3000)

        links = page.locator(f"#notificationsPane a[href*='{filename}']")
        count = links.count()
        remaining = int(deadline - time.time())
        print(f"  check {attempt + 1}: {count} match(es)  ({remaining}s remaining)")

        if count > 0:
            href = links.first.get_attribute("href")
            print(f"  File ready: {href}")

            # Build absolute URL from the page's base (before the hash)
            base_url = page.url.split("#")[0].rstrip("/") + "/"
            # base_url looks like: https://hsio.qad.com/clouderp/
            # But the QAD page URL ends with /clouderp/#/..., need one level up check:
            if "/clouderp/" not in base_url:
                base_url = page.url.split("?")[0].rsplit("/", 1)[0] + "/"
            else:
                base_url = base_url.split("/clouderp/")[0] + "/clouderp/"

            full_url = base_url + href
            print(f"  Downloading from: {full_url}")

            # Use page's authenticated session — avoids click/navigation issues entirely
            response = page.request.get(full_url)
            if not response.ok:
                raise Exception(f"Download request failed: {response.status} {response.status_text}")

            # Filename is in the fileName= query param of the href
            filename = href.split("fileName=")[-1] if "fileName=" in href else "download.xlsx"
            out_path = output_dir / filename
            out_path.write_bytes(response.body())
            print(f"  Saved to: {out_path.resolve()}")
            return out_path

        page.wait_for_timeout(poll_interval_sec * 1000)
        attempt += 1

    raise TimeoutError(f"File matching '{filename}' not found in inbox after {max_minutes} min")

def js_click(locator) -> None:
    """Fire a click entirely in JavaScript — no Playwright viewport check."""
    locator.evaluate("""el => {
        el.scrollIntoView({block:'nearest', behavior:'instant'});
        ['mousedown','mouseup','click'].forEach(t =>
            el.dispatchEvent(new MouseEvent(t, {bubbles:true, cancelable:true, view:window}))
        );
    }""")

def set_cost_set(page, value: str):
    # 1. Open the Cost Set dropdown via JS (no viewport check)
    cost_dropdown = page.locator("span.k-dropdown-wrap", has_text="Cost Set").filter(
        has=page.locator("span.k-input:text-is('Cost Set')")
    ).first
    cost_dropdown.wait_for(state="visible", timeout=2000)
    js_click(cost_dropdown)

    # Optional: pick from dropdown list if it appears
    try:
        listbox = page.locator(".k-list-container:visible")
        listbox.wait_for(timeout=3000)
        option = listbox.locator("li").filter(has_text=value)
        if option.count() > 0:
            js_click(option.first)
    except:
        pass  # no dropdown list → manual input mode

    # 2. Focus the input field via JS, clear it, then type via keyboard
    input_box = page.locator("#scString1_1")
    input_box.wait_for(state="visible", timeout=10000)
    input_box.evaluate("el => { el.scrollIntoView({block:'nearest',behavior:'instant'}); el.focus(); el.value=''; el.dispatchEvent(new Event('input',{bubbles:true})); }")
    page.keyboard.type(value, delay=50)

    # 3. Trigger blur so Angular's ng-model picks up the value
    page.keyboard.press("Tab")

def set_cost_set_type(page, value: str):
    dropdown = page.locator("span.k-dropdown-wrap").filter(has_text="GL")
    dropdown.wait_for(state="visible", timeout=10000)
    dropdown.click()

    listbox = page.locator(".k-list-container:visible")
    listbox.wait_for(state="visible", timeout=5000)

    option = listbox.locator("li").filter(has_text=value)
    option.first.wait_for(state="visible", timeout=5000)
    option.first.click()

def click_item_cost_search(page):
    search_btn = page.locator("#btnSaveSearchCond")

    search_btn.wait_for(state="visible", timeout=10000)
    search_btn.click()
    page.wait_for_timeout(timeout=10000)

def click_item_cost_modal_export(page):
    page.locator("#qMoreToolbarButton").wait_for(state="visible", timeout=10000)
    page.locator("#qMoreToolbarButton").click()

    page.locator("#browseExportButton").wait_for(state="visible", timeout=10000)
    page.locator("#browseExportButton").click()

    # Wait for Export modal
    modal_title = page.locator("#kendoWindowChildTitle #titleText")
    modal_title.wait_for(state="visible", timeout=15000)

    print("Export modal opened:", modal_title.inner_text())



def select_field(filter_row: Locator, field_name: str) -> None:
    dropdown = filter_row.locator('[id^="scWrap_scFieldList_"] .k-input')
    dropdown.click()

    popup_option = filter_row.page.get_by_role("option", name=field_name).last
    popup_option.wait_for(state="visible", timeout=5000)
    popup_option.click()




def wait_clickable(locator: Locator) -> Locator:
    locator.wait_for(state="visible", timeout=10000)
    expect(locator).to_be_enabled(timeout=10000)
    locator.click(trial=True)
    return locator


def select_kendo_option(dropdown: Locator, option_text: str) -> None:
    page = dropdown.page

    wait_clickable(dropdown).click()

    option = page.get_by_role("option", name=option_text, exact=True)
    option.wait_for(state="visible", timeout=10000)
    option.click(timeout=10000)


def get_row(container: Locator, seq: int) -> Locator:
    return container.locator(f'tr[data-seq="{seq}"]')


def get_field_dropdown(row: Locator, seq: int) -> Locator:
    return row.locator(f"#scFieldList_{seq}").locator("xpath=..").locator(".k-input")


def get_operator_dropdown(row: Locator, seq: int) -> Locator:
    return row.locator(f"#scCondList_{seq}").locator("xpath=..").locator(".k-input")


def fill_value_inputs(row: Locator, seq: int, value1: str, value2: str, operator: str) -> None:
    input1 = get_value1_input(row, seq)
    wait_clickable(input1)
    input1.fill(value1)
    input1.press("Tab")

    if operator.lower() == "range" and value2:
        input2 = get_value2_input(row, seq)
        wait_clickable(input2)
        input2.fill(value2)
        input2.press("Tab")


def click_add_row(container: Locator) -> None:
    add_btn = container.locator("#btnAddSearchCond").last
    wait_clickable(add_btn).click()


def click_add_filter_row(filter_row: Locator) -> None:
    add_btn = filter_row.locator("#btnAddSearchCond").last
    wait_clickable(add_btn).click()


def apply_advanced_search(page: Page) -> None:
    search_btn = page.locator("#btnSaveSearchCond")
    wait_clickable(search_btn).click()




def click_export_modal_button(page, button_text: str):
    modal = page.locator("#kendoWindowChildTitle").locator("..")

    button = modal.locator("button, a").filter(has_text=button_text)
    button.first.wait_for(state="visible", timeout=10000)
    button.first.click()


def get_value1_input(row: Locator, seq: int) -> Locator:
    string_input = row.locator(f"#scString1_{seq}")

    if string_input.count() > 0:
        return string_input

    numeric_hidden = row.locator(f"#scDecimal1_{seq}")
    return numeric_hidden.locator("xpath=..").locator("input.k-formatted-value")


def get_value2_input(row: Locator, seq: int) -> Locator:
    string_input = row.locator(f"#scString2_{seq}")

    if string_input.count() > 0:
        return string_input

    numeric_hidden = row.locator(f"#scDecimal2_{seq}")
    return numeric_hidden.locator("xpath=..").locator("input.k-formatted-value")

    
def get_export_frame(page, timeout_ms: int = 20000):
    """Poll all frames until one contains the export dialog, then return it."""
    import time
    timeout_ms = 60000
    deadline = time.time() + timeout_ms / 1000
    last_print = 0.0

    while time.time() < deadline:
        now = time.time()
        if now - last_print >= 3:
            urls = [f.url.split("?")[0][-50:] for f in page.frames]
            print(f"  frames ({len(page.frames)}): {urls}")
            last_print = now

        for frame in page.frames:
            try:
                el = frame.query_selector("#browseExportDialog_fileNameInput")
                if el is not None:
                    print(f"  found export frame: {frame.url}")
                    return frame
            except Exception:
                continue

        page.wait_for_timeout(500)

    print("Timeout — all frames at failure:")
    for f in page.frames:
        print(f"  - {f.url}")
    raise Exception(f"Export dialog iframe not found within {timeout_ms}ms")








def go_to_revenue(page: Page, domain: str, run_id: str):
    print("Revenue URL")
    settings = load_settings()
    revenue_url = settings.revenue_url
    page.goto(revenue_url, wait_until="domcontentloaded")
    # try:
    #     wait_for_stable_rows(page, ".qViewListPane table tbody tr",timeout=settings.revenue_page_loading_timeout_seconds*1000)
    # except Exception as e:
    #     traceback.print_exc()
    #     print("Error in loading the frame")
    browse_filters = page.locator("#tbQuickSearch_BrowseDataGrid")
    browse_filters.wait_for(state="visible", timeout=settings.revenue_page_loading_timeout_seconds*1000)

    # wait until enabled (not disabled)
    expect(browse_filters).to_be_enabled()

    # optional: ensure truly clickable
    browse_filters.click(trial=True)
    
    print("Revenue page loaded")

    # advance_search = page.locator("#btnSearchAdvance")

    # # 1. visible
    # advance_search.wait_for(state="visible", timeout=20000)

    # # 2. enabled
    # expect(advance_search).to_be_enabled()

    # # 3. actually clickable (no overlay, no animation)
    # advance_search.click(trial=True)
    # advance_search.click()

    # add_filter(page,seq=1,field_name="INV_YYYYMM",operator="equals",value1="202401")
    # click_add_filter_row(page)
    # add_filter(page,seq=2,    field_name="EXT GM(USD)",    operator="range",    value1="100",    value2="500",)
    # apply_advanced_search(page)
    # pass

    # Reset scroll on both the window and QAD's inner content container
    # cost_set_value = domain_item_cost_mapping[domain]["cost_set"]
    # print(f"Item Cost: Cost Set Value {domain} : {cost_set_value}")
    # set_cost_set(page, cost_set_value)
    # page.wait_for_timeout(500)
    # click_item_cost_search(page)
    # page.wait_for_timeout(500)
    # export_item_site_cost_data(page, domain, run_id)


def find_revenue_filters() -> tuple[str,str]:
    return "202604","0"


def apply_filters(container: Locator, filters: List[Dict[str, str]]) -> None:
    for i, f in enumerate(filters, start=1):
        row = get_row(container, i)
        row.wait_for(state="visible", timeout=10000)

        # Field
        field_dropdown = get_field_dropdown(row, i)
        select_kendo_option(field_dropdown, f["field_name"])

        # Operator
        operator_dropdown = get_operator_dropdown(row, i)
        select_kendo_option(operator_dropdown, f["operator"])

        # Values
        fill_value_inputs(
            row,
            i,
            f.get("value1", ""),
            f.get("value2", ""),
            f["operator"],
        )

        # Add next row if not last
        if i < len(filters):
            click_add_row(container)




def add_browse_filters(page: Page):
    browse_filters = page.locator("#tbQuickSearch_BrowseDataGrid")
    browse_filters.wait_for(state="visible", timeout=settings.revenue_page_loading_timeout_seconds*1000)

    # wait until enabled (not disabled)
    expect(browse_filters).to_be_enabled()

    # optional: ensure truly clickable
    browse_filters.click(trial=True)
    
    pass
    print("clicking advance search")

    advance_search_show_button = page.locator("#btnSearchAdvance")

    # 1. visible
    advance_search_show_button.wait_for(state="visible", timeout=20000)

    # 2. enabled
    expect(advance_search_show_button).to_be_enabled()

    # 3. actually clickable (no overlay, no animation)
    advance_search_show_button.click(trial=True)
    advance_search_show_button.click()
    yyyymm,amount = find_revenue_filters()


    container = page.locator("#browseAdvanceSearchPopup")
    filters = [
    {"field_name": "INV_YYYYMM", "operator": "equals", "value1": "202604", "value2": ""},
    # {"field_name": "EXT GM(USD)", "operator": "greater than", "value1": "10", "value2": ""}  ,
    # {"field_name": "Cust Type", "operator": "equals", "value1": "DIS", "value2": ""}  
    ]
    apply_filters(container, filters)
    conditional_search_button=container.locator("#btnSaveSearchCond")
    conditional_search_button.wait_for(state="visible", timeout=20000)
    expect(conditional_search_button).to_be_enabled()
    conditional_search_button.click()
    print("Waiting for search result")
    topsearch = page.locator("#btnBrowseSearch")
    topsearch.wait_for(state="visible", timeout=settings.revenue_page_loading_timeout_seconds*1000)
    topsearch.click(trial=True)
    print("search completed")
    pass


def export_data(page, domain: str,filename: str):
    print("click more")
    page.locator("#qMoreToolbarButton").wait_for(state="visible", timeout=10000)
    page.locator("#qMoreToolbarButton").click(force=True)
    page.wait_for_timeout(5000)

    print("click export")
    page.locator("#browseExportButton").wait_for(state="visible", timeout=10000)
    page.locator("#browseExportButton").click(force=True)
    page.wait_for_timeout(5000)

    print("waiting for export iframe")
    frame = get_export_frame(page, timeout_ms=60000)

    #filename = f"{domain_item_cost_mapping[domain]['filename_prefix']}_{run_id}"
    print(f"setting export filename: {filename}")

    file_input = frame.locator("#browseExportDialog_fileNameInput")
    file_input.wait_for(state="visible", timeout=10000)
    file_input.fill("")
    file_input.type(filename, delay=50)
    file_input.press("Tab")

    export_btn = frame.locator("#browseExportBtnExport")
    export_btn.wait_for(state="visible", timeout=10000)
    export_btn.click(force=True)

    print("export submitted")


settings = load_settings()

def main() -> None:

    parser = argparse.ArgumentParser(description="Download files from QAD WebShell using Playwright.")
    parser.add_argument("--channel", choices=["chrome", "msedge"], help="Use installed browser channel instead of bundled Chromium.")
    parser.add_argument("--cdp-url", default="http://localhost:9222", help="CDP endpoint of a running browser (default: http://localhost:9222).")
    parser.add_argument("--no-cdp", action="store_true", help="Launch a new browser instead of connecting to an existing one.")

    
    args = parser.parse_args()

    use_cdp = not args.no_cdp
    use_cdp = False

    if use_cdp:
        print(f"Connecting to browser at {args.cdp_url} ...")
        try:
            pw, context, page = connect_cdp(
                cdp_url=args.cdp_url,
                download_dir=settings.download_dir,
            )
            print("Connected. Using existing browser session — no login needed.")
            page.goto(settings.qad_url, wait_until="domcontentloaded")
        except Exception as e:
            print(f"Could not connect to browser at {args.cdp_url}: {e}")
            print("Make sure start_browser.bat is running, then retry.")
            return
    else:
        print("Launching New Browser Window")
        pw, context, page = launch_persistent_context(
            user_data_dir=settings.user_data_dir,
            download_dir=settings.download_dir,
            headless=settings.headless,
            channel=args.channel,
        )
    context.tracing.start(screenshots=True, snapshots=True, sources=True)

    load_auth(context)
    page.goto(settings.qad_url, wait_until="domcontentloaded")
    if not is_logged_in(page):
        print("Login required, signing in...")
        try:
            do_login(page)
            enter_microsoft_password(page, password=password)
            save_auth(context)
        except Exception as e:
            print(f"Unable to login: {e}")
    else:
            print("Already logged in")
            save_auth(context)
        


    run_id = get_run_id()
    print(f"run_id: {run_id}")

    for domain, cfg in domain_revenue.items():
        print(f"\n--- {domain} ---")
        try:
            go_to_domain(page, domain)
            go_to_revenue(page, domain, run_id)
            add_browse_filters(page)
            print("export triggered")
            filename = f"{domain_revenue[domain]['filename_prefix']}_{run_id}"

            export_data(page,domain,filename)

            open_inbox(page)
            downloaded = poll_inbox_for_download(
                page=page,
                filename=filename,
                output_dir=settings.output_dir
            )
            print(f"Done: {downloaded}")

        except Exception as e:
            print(f"Error on {domain}: {e}")
            traceback.print_exc()
            context.tracing.stop(path=f"logs/trace_{domain}.zip")
            page.screenshot(path=f"logs/failure_{domain}.png", full_page=True)
            #print(page.locator("body").inner_text(timeout=5000))
            page.on("console", lambda msg: print("CONSOLE:", msg.type, msg.text))
            page.on("pageerror", lambda err: print("PAGEERROR:", err))
            page.on("requestfailed", lambda req: print("FAILED:", req.url, req.failure))
            print(f"Unable to process {domain}")
            context.close()
            exit(0)


    
    if use_cdp:
        page.close()   # close only the tab we opened; leave the browser running
    else:
        context.close()
    pw.stop()


    # try:
    #     if args.manual_login:
    #         wait_for_manual_login(page, settings.qad_url, settings.login_timeout_seconds)
    #     else:
    #         page.goto(settings.qad_url, wait_until="domcontentloaded")

    #     click_steps(page, clicks)

    #     if download_selector:
    #         download_from_selector(
    #             page=page,
    #             selector=download_selector,
    #             download_dir=settings.download_dir,
    #             timeout_seconds=settings.download_timeout_seconds,
    #             filename_prefix=filename_prefix,
    #         )
    #     else:
    #         print("No --download-selector provided. Browser session/profile is ready.")
    #         print("Use --manual-login first, then rerun with selectors or a workflow JSON.")
    # finally:
    #     context.close()
    #     playwright.stop()


if __name__ == "__main__":
    main()
