"""
eBay login via Playwright browser automation.

Uses a persistent browser context so cookies survive between runs.
First login is headed (visible) so the user can handle CAPTCHAs / 2FA.
Subsequent runs reuse saved cookies and run headless.
"""
import re
from pathlib import Path
from typing import Optional

from playwright.sync_api import Page, BrowserContext, sync_playwright, Playwright

import config
from utils import get_logger

LOG = get_logger(__name__)

EBAY_SIGN_IN_URL = "https://signin.ebay.com/ws/eBayISAPI.dll?SignIn"
EBAY_HOME_URL = "https://www.ebay.com"


def _has_session(session_dir: Path) -> bool:
    """Return True if there are saved cookie/state files from a previous session."""
    if not session_dir.exists():
        return False
    entries = list(session_dir.iterdir())
    return len(entries) > 0


def _session_dir_for_account(username: str) -> Path:
    """
    Return browser session directory for the given eBay account (email/username).
    Each account gets its own subfolder under config.BROWSER_SESSION_DIR.
    """
    if not (username or "").strip():
        username = config.EBAY_USERNAME or "default"
    safe = re.sub(r"[^\w\-.]", "_", (username or "default").strip()) or "default"
    return config.BROWSER_SESSION_DIR / safe


def _session_dir_for_current_account() -> Path:
    """Convenience: session dir for config.EBAY_USERNAME (CLI/.env)."""
    return _session_dir_for_account(config.EBAY_USERNAME or "")


def is_logged_in(page: Page) -> bool:
    """Check whether the current page shows a logged-in eBay session."""
    try:
        page.goto(EBAY_HOME_URL, wait_until="domcontentloaded", timeout=config.REQUEST_TIMEOUT)
        # Logged-in users see a greeting or "My eBay" link; guests see "Sign in"
        sign_in_btn = page.locator('a[href*="signin"], a:text("Sign in")')
        if sign_in_btn.count() > 0 and sign_in_btn.first.is_visible():
            return False
        return True
    except Exception:
        return False


def _perform_login(page: Page, username: Optional[str] = None, password: Optional[str] = None) -> None:
    """Navigate to eBay sign-in and auto-fill credentials (from args or config)."""
    LOG.info("Navigating to eBay sign-in page...")
    page.goto(EBAY_SIGN_IN_URL, wait_until="domcontentloaded", timeout=config.REQUEST_TIMEOUT)

    username = username if username is not None else config.EBAY_USERNAME
    password = password if password is not None else config.EBAY_PASSWORD

    if username:
        user_input = page.locator('input#userid')
        user_input.wait_for(state="visible", timeout=15000)
        user_input.fill(username)
        page.locator('button#signin-continue-btn, button[type="submit"]').first.click()
        page.wait_for_timeout(2000)

    if password:
        pass_input = page.locator('input#pass')
        try:
            pass_input.wait_for(state="visible", timeout=10000)
            pass_input.fill(password)
            page.locator('button#sgnBt, button[type="submit"]').first.click()
        except Exception:
            LOG.info("Password field not found; user may need to enter it manually.")

    # Wait for either redirect to home or user to finish manually (CAPTCHA / 2FA)
    LOG.info("Waiting for login to complete (handle any CAPTCHA or 2FA in the browser)...")
    try:
        page.wait_for_url("**/myebay/**", timeout=120000)
    except Exception:
        try:
            page.wait_for_url("**ebay.com**", timeout=120000)
        except Exception:
            LOG.warning("Login wait timed out. Check the browser window.")


def login_interactive(username: Optional[str] = None, password: Optional[str] = None) -> None:
    """
    Open a visible browser window, log in to eBay (auto-filling credentials),
    and save the session cookies for future headless use.
    If username/password are provided, that account's session dir is used; else config.
    """
    account = (username or config.EBAY_USERNAME or "").strip() or "default"
    session_dir_path = _session_dir_for_account(account)
    session_dir = str(session_dir_path)
    with sync_playwright() as pw:
        context = pw.chromium.launch_persistent_context(
            session_dir,
            headless=False,
            args=["--disable-blink-features=AutomationControlled"],
        )
        page = context.pages[0] if context.pages else context.new_page()

        if is_logged_in(page):
            LOG.info("Already logged in to eBay.")
        else:
            _perform_login(page, username=username, password=password)

        # Give user time to finish any manual steps then save
        page.wait_for_timeout(3000)
        context.close()
    LOG.info("Browser session saved to %s", session_dir_path)


def get_logged_in_context(
    pw: Playwright,
    headless: bool = True,
    username: Optional[str] = None,
    password: Optional[str] = None,
) -> BrowserContext:
    """
    Return a Playwright browser context with saved eBay session cookies.
    If username/password are provided, that account's session is used; else config.
    """
    account = (username or config.EBAY_USERNAME or "").strip() or "default"
    session_dir_path = _session_dir_for_account(account)
    session_dir = str(session_dir_path)
    has_session = _has_session(session_dir_path)

    if not has_session:
        headless = False
        LOG.info("No saved session; opening visible browser for first login.")

    context = pw.chromium.launch_persistent_context(
        session_dir,
        headless=headless,
        args=["--disable-blink-features=AutomationControlled"],
    )
    page = context.pages[0] if context.pages else context.new_page()

    if not is_logged_in(page):
        if headless:
            context.close()
            LOG.info("Session expired; re-opening visible browser for login.")
            context = pw.chromium.launch_persistent_context(
                session_dir,
                headless=False,
                args=["--disable-blink-features=AutomationControlled"],
            )
            page = context.pages[0] if context.pages else context.new_page()
        _perform_login(page, username=username, password=password)
        page.wait_for_timeout(3000)

    return context
