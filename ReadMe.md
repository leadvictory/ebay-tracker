# eBay Purchase Tracker

Track your eBay buyer orders and sync them to a Google Sheet using browser automation (no eBay developer account needed).

## Setup

1. **Copy environment template**
   ```bash
   cp .env.example .env
   ```
2. **eBay credentials** – Set your eBay login in `.env`:
   - `EBAY_USERNAME` and `EBAY_PASSWORD`
3. **Google Sheet** – Create a Google Cloud project, enable Sheets API, create a service account, download JSON key. Set:
   - `GOOGLE_CREDENTIALS_PATH` (path to the JSON key file)
   - `GOOGLE_SHEET_ID` (the ID from your sheet's URL: `https://docs.google.com/spreadsheets/d/<GOOGLE_SHEET_ID>/edit`).
   - Share the sheet with the service account email (Editor access).
4. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   playwright install chromium
   ```

## Commands

- **Login to eBay (first time)**
  ```bash
  python main.py login
  ```
  Opens a browser window. The app auto-fills your credentials. Complete any CAPTCHA or 2FA manually. Session is saved for future syncs.

- **Sync orders to sheet**
  ```bash
  python main.py sync
  ```
  Scrapes your eBay purchase history and writes it to the Google Sheet. If the saved session expired, a browser window opens for re-login.

- **Demo sync (test without eBay)**
  ```bash
  python main.py sync --demo
  ```
  Writes sample data to the sheet (no eBay login needed).

## Desktop UI

```bash
python ui.py
```

A Tkinter window with:
- **Account dropdown** – Select which eBay account to use. Add accounts with **Add account** (email + password saved in `data/accounts.json`); remove with **Remove**. No need to set eBay credentials in `.env` when using the UI.
- **Login to eBay** – Opens browser for the selected account and saves that account’s session.
- **Sync Orders** – Scrapes and syncs the selected account’s orders to the Google Sheet (tab named by email).
- **Sync Demo** – Writes sample data to the Sheet1 tab.
- **Open Google Sheet** – Opens your sheet in the browser.
- **Need help?** – Step-by-step setup guide.

## How it works

1. **Playwright** opens a Chromium browser with a persistent session (`data/browser_session/`).
2. First login is **visible** (headed) so you can handle CAPTCHAs or 2FA.
3. After login, cookies are saved. Future syncs run **headless** (background).
4. The scraper navigates to your purchase history and extracts order data.
5. Data is written to the Google Sheet (header row + one row per item).
6. **Image Path** column stores the relative path to the item thumbnail saved under `data/images/` (e.g. `images/12345.jpg`). Images are downloaded at sync time so you have a permanent local copy; the sheet path is relative to the project folder.
7. For real syncs, orders are written to a worksheet (tab) named after your `EBAY_USERNAME` (e.g. your eBay email). This lets you reuse the **same** Google Sheet for multiple eBay accounts, each in its own tab.

## Build standalone Windows app

1. **Build the executable** (installs deps and Chromium, then bundles them into the exe):
   - Double-click `build_windows_ui.bat`, or run it from a terminal in the project folder.
2. **Output:** `dist\eBayPurchaseTrackerUI.exe`. The exe **includes Chromium**, so it runs on PCs **without Python**.
3. **To run on another PC:** Copy the exe to a folder; put `.env` and `google_credentials.json` in the same folder. No need to install Python or Playwright.

If you use an older build that did not bundle Chromium, Login will show an error. Rebuild with `build_windows_ui.bat` to get a self-contained exe.

**macOS:** run `chmod +x build_mac_ui.sh` then `./build_mac_ui.sh` (output in `dist/`).
