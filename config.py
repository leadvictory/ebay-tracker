"""
Configuration for eBay Purchase Tracker.
Load from environment variables or .env file. Never commit secrets.

Uses Playwright browser automation to log in to eBay and scrape purchase history.
This module also supports frozen executables (PyInstaller/onefile).
"""
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# Base paths (support both normal Python and PyInstaller-frozen executable)
if getattr(sys, "frozen", False) and hasattr(sys, "executable"):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
IMAGES_DIR = DATA_DIR / "images"
LOGS_DIR = DATA_DIR / "logs"
BROWSER_SESSION_DIR = DATA_DIR / "browser_session"
ACCOUNTS_FILE = DATA_DIR / "accounts.json"

# eBay credentials (used by Playwright to auto-fill the login form)
EBAY_USERNAME = os.getenv("EBAY_USERNAME", "")
EBAY_PASSWORD = os.getenv("EBAY_PASSWORD", "")

# Google Sheets (use service account JSON path)
GOOGLE_CREDENTIALS_PATH = os.getenv("GOOGLE_CREDENTIALS_PATH", str(BASE_DIR / "google_credentials.json"))
GOOGLE_SHEET_ID = os.getenv("GOOGLE_SHEET_ID", "")

# Scraper
EBAY_ORDERS_DAYS_BACK = int(os.getenv("EBAY_ORDERS_DAYS_BACK", "365"))
REQUEST_TIMEOUT = 60000  # Playwright timeout in ms

# Ensure dirs exist
IMAGES_DIR.mkdir(parents=True, exist_ok=True)
LOGS_DIR.mkdir(parents=True, exist_ok=True)
BROWSER_SESSION_DIR.mkdir(parents=True, exist_ok=True)

# When running as PyInstaller frozen exe, point Playwright at Chromium so Login works without Python.
# 1) Use browser bundled inside the exe (extracted to _MEIPASS) if present.
# 2) Else use a "browser" folder next to the exe (user can copy it there).
if getattr(sys, "frozen", False):
    _meipass = getattr(sys, "_MEIPASS", None)
    _bundled = Path(_meipass) / "browser" if _meipass else None
    _next_to_exe = BASE_DIR / "browser"
    if _bundled and _bundled.is_dir():
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(_bundled)
    elif _next_to_exe.is_dir():
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(_next_to_exe))
