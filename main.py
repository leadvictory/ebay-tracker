#!/usr/bin/env python3
"""
eBay Purchase Tracker – CLI entry point.

Commands:
  login         Open a browser window to log in to eBay (saves session for future use).
  sync          Scrape eBay purchase history and sync to Google Sheet.
  sync --demo   Test full flow without eBay: write sample orders to the sheet.
"""
import argparse
import sys

import config  # noqa: F401 - load .env

from auth import login_interactive
from scraper import fetch_orders
from services import sync_orders_to_sheet, sync_orders_for_account
from utils import get_logger
from utils.constants import SHEET_HEADERS
from utils.helpers import google_sheet_url

LOG = get_logger(__name__)


def _print_sheet_link() -> None:
    """Print clickable Google Sheet URL if GOOGLE_SHEET_ID is set."""
    url = google_sheet_url(config.GOOGLE_SHEET_ID)
    if url:
        print(f"Open sheet: {url}")


def get_demo_orders():
    """Return sample order rows (same shape as real data) for testing without eBay."""
    return [
        {
            SHEET_HEADERS[0]: "DEMO-ORDER-001",
            SHEET_HEADERS[1]: "2025-02-15",
            SHEET_HEADERS[2]: "123456789012",
            SHEET_HEADERS[3]: "Sample Item A – Demo",
            SHEET_HEADERS[4]: "1",
            SHEET_HEADERS[5]: "29.99",
            SHEET_HEADERS[6]: "29.99",
            SHEET_HEADERS[7]: "USD",
            SHEET_HEADERS[8]: "Completed",
            SHEET_HEADERS[9]: "demo_seller_1",
            SHEET_HEADERS[10]: "",
            SHEET_HEADERS[11]: "DEMO-TXN-001",
        },
        {
            SHEET_HEADERS[0]: "DEMO-ORDER-001",
            SHEET_HEADERS[1]: "2025-02-15",
            SHEET_HEADERS[2]: "987654321098",
            SHEET_HEADERS[3]: "Sample Item B – Demo",
            SHEET_HEADERS[4]: "2",
            SHEET_HEADERS[5]: "14.50",
            SHEET_HEADERS[6]: "29.00",
            SHEET_HEADERS[7]: "USD",
            SHEET_HEADERS[8]: "Completed",
            SHEET_HEADERS[9]: "demo_seller_1",
            SHEET_HEADERS[10]: "",
            SHEET_HEADERS[11]: "DEMO-TXN-002",
        },
        {
            SHEET_HEADERS[0]: "DEMO-ORDER-002",
            SHEET_HEADERS[1]: "2025-03-01",
            SHEET_HEADERS[2]: "555555555555",
            SHEET_HEADERS[3]: "Another Demo Product",
            SHEET_HEADERS[4]: "1",
            SHEET_HEADERS[5]: "9.99",
            SHEET_HEADERS[6]: "9.99",
            SHEET_HEADERS[7]: "USD",
            SHEET_HEADERS[8]: "Active",
            SHEET_HEADERS[9]: "demo_seller_2",
            SHEET_HEADERS[10]: "",
            SHEET_HEADERS[11]: "DEMO-TXN-003",
        },
    ]


def cmd_login() -> None:
    """Open a visible browser to log in to eBay and save the session."""
    if not config.EBAY_USERNAME or not config.EBAY_PASSWORD:
        print("Set EBAY_USERNAME and EBAY_PASSWORD in .env (see .env.example).")
        sys.exit(1)
    try:
        login_interactive()
        print("eBay login session saved. You can now run: python main.py sync")
    except Exception as e:
        LOG.exception("Login failed")
        print(f"Login failed: {e}")
        sys.exit(1)


def cmd_sync(demo: bool = False) -> None:
    """Scrape eBay orders and sync to Google Sheet. Use --demo to test without eBay."""
    if not config.GOOGLE_SHEET_ID:
        print("Set GOOGLE_SHEET_ID in .env to the ID of your Google Sheet.")
        sys.exit(1)

    if demo:
        rows = get_demo_orders()
        LOG.info("Using %s demo rows (no eBay scraping).", len(rows))
        try:
            # Demo data always goes to the default 'Sheet1' tab.
            sync_orders_to_sheet(rows, config.GOOGLE_SHEET_ID, worksheet_name="Sheet1")
            print(f"Demo: synced {len(rows)} sample rows to Google Sheet (tab: Sheet1).")
            _print_sheet_link()
        except Exception as e:
            LOG.exception("Failed to sync demo data to sheet")
            print(f"Sheet sync failed: {e}")
            sys.exit(1)
        return

    if not config.EBAY_USERNAME or not config.EBAY_PASSWORD:
        print("Set EBAY_USERNAME and EBAY_PASSWORD in .env (see .env.example).")
        sys.exit(1)

    try:
        rows = fetch_orders()
        LOG.info("Scraped %s order line items.", len(rows))
    except Exception as e:
        LOG.exception("Failed to scrape orders")
        print(f"Scrape orders failed: {e}")
        sys.exit(1)

    if not rows:
        print("No orders found.")
        return

    try:
        # Real orders go to a tab named after the eBay username/email.
        sync_orders_for_account(rows, config.GOOGLE_SHEET_ID, config.EBAY_USERNAME)
        print(
            f"Synced {len(rows)} rows to Google Sheet "
            f"(tab: {config.EBAY_USERNAME or 'Sheet1'})."
        )
        _print_sheet_link()
    except Exception as e:
        LOG.exception("Failed to sync to sheet")
        print(f"Sheet sync failed: {e}")
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="eBay Purchase Tracker")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("login", help="Open browser to log in to eBay (saves session)")

    sync_parser = subparsers.add_parser("sync", help="Scrape orders and sync to Google Sheet")
    sync_parser.add_argument("--demo", action="store_true", help="Use sample data only (no eBay) – for testing")

    args = parser.parse_args()
    if args.command == "login":
        cmd_login()
    elif args.command == "sync":
        cmd_sync(demo=getattr(args, "demo", False))
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
