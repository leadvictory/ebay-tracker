"""
Desktop UI for eBay Purchase Tracker (Tkinter + Playwright).

Run:
    python ui.py
"""
import json
import threading
import webbrowser
import tkinter as tk
from pathlib import Path
from tkinter import messagebox
from tkinter.scrolledtext import ScrolledText
from tkinter import ttk

import config  # noqa: F401 - loads .env
from utils import get_logger
from utils.helpers import google_sheet_url

ACCOUNTS_FILE = getattr(config, "ACCOUNTS_FILE", config.DATA_DIR / "accounts.json")


def load_accounts():
    """Load saved eBay accounts from data/accounts.json. Returns list of {email, password}."""
    path = Path(ACCOUNTS_FILE)
    if not path.exists():
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("accounts", [])
    except Exception:
        return []


def save_accounts(accounts: list) -> None:
    """Save accounts to data/accounts.json."""
    path = Path(ACCOUNTS_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"accounts": accounts}, f, indent=2)


HELP_TEXT = """
eBay Purchase Tracker – Setup Guide
===================================

1. GOOGLE SHEET (where orders are synced)
   - Go to https://sheets.google.com and create a new spreadsheet.
   - In .env set: GOOGLE_SHEET_ID=your_sheet_id_here
     and GOOGLE_CREDENTIALS_PATH=google_credentials.json
   - Share the sheet with your service account email (Editor access).

2. EBAY ACCOUNTS (in the app – no .env needed)
   - Add one or more eBay accounts with "Add account" (email + password).
   - Select an account from the dropdown, then "Login to eBay" to save that
     account's session. Each account has its own saved session.
   - Use "Sync Orders" to scrape and sync the selected account to the sheet
     (orders go to a tab named after that account's email).

3. OPEN SHEET – Click "Open Google Sheet" to view your tracker.
"""


LOG = get_logger(__name__)


def main() -> None:
    root = tk.Tk()
    root.title("eBay Purchase Tracker")
    root.geometry("780x500")
    root.minsize(720, 460)

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass

    background = "#f3f4f6"
    surface = "#ffffff"
    accent = "#2563eb"
    text_primary = "#111827"
    text_muted = "#6b7280"
    green = "#16a34a"

    root.configure(bg=background)
    try:
        root.wm_attributes("-alpha", 0.94)
    except Exception:
        pass

    style.configure("Background.TFrame", background=background)
    style.configure("Surface.TFrame", background=surface, relief="flat")
    style.configure("Title.TLabel", font=("Segoe UI", 16, "bold"), foreground=text_primary, background=background)
    style.configure("Subtitle.TLabel", font=("Segoe UI", 10), foreground=text_muted, background=background)
    style.configure("Section.TLabel", font=("Segoe UI", 11, "bold"), foreground=text_primary, background=surface)
    style.configure("Body.TLabel", font=("Segoe UI", 10), foreground=text_primary, background=surface)
    style.configure("Accent.TButton", font=("Segoe UI", 10, "bold"), foreground="white", background=accent)
    style.map("Accent.TButton", background=[("active", "#1d4ed8")])
    style.configure("Green.TButton", font=("Segoe UI", 10, "bold"), foreground="white", background=green)
    style.map("Green.TButton", background=[("active", "#15803d")])
    style.configure("Link.TButton", font=("Segoe UI", 10, "underline"), foreground=accent, background=background, relief="flat")
    style.configure("Status.TLabel", font=("Segoe UI", 10), foreground=text_muted, background=surface)

    _link_counter = [0]
    _url_re = __import__("re").compile(r'(https?://\S+)')

    def _on_link_click(url: str) -> None:
        webbrowser.open(url)

    def log_to_result(msg: str) -> None:
        result_text.config(state="normal")
        parts = _url_re.split(msg)
        for part in parts:
            if _url_re.match(part):
                tag = f"link{_link_counter[0]}"
                _link_counter[0] += 1
                result_text.insert(tk.END, part, tag)
                result_text.tag_config(tag, foreground=accent, underline=True)
                url = part
                result_text.tag_bind(tag, "<Button-1>", lambda e, u=url: _on_link_click(u))
                result_text.tag_bind(tag, "<Enter>", lambda e: result_text.config(cursor="hand2"))
                result_text.tag_bind(tag, "<Leave>", lambda e: result_text.config(cursor=""))
            else:
                result_text.insert(tk.END, part)
        result_text.insert(tk.END, "\n")
        result_text.see(tk.END)
        result_text.config(state="disabled")
        short = msg[:80] + "..." if len(msg) > 80 else msg
        status_var.set(short)

    def set_status(msg: str) -> None:
        """Update the one-line status bar only."""
        status_var.set(msg)

    def clear_result() -> None:
        result_text.config(state="normal")
        result_text.delete("1.0", tk.END)
        result_text.config(state="disabled")

    def open_google_sheet() -> None:
        url = google_sheet_url(config.GOOGLE_SHEET_ID)
        if not url:
            messagebox.showwarning("No sheet configured", "Set GOOGLE_SHEET_ID in .env.")
            return
        webbrowser.open(url)

    def show_help() -> None:
        win = tk.Toplevel(root)
        win.title("Setup guide")
        win.geometry("720x520")
        win.configure(bg=background)
        text = ScrolledText(win, wrap=tk.WORD, font=("Segoe UI", 10), padx=12, pady=12, bg=surface, fg=text_primary)
        text.pack(fill="both", expand=True)
        text.insert("1.0", HELP_TEXT.strip())
        text.config(state="disabled")

    def get_selected_account():
        """Return (email, password) for the account selected in the dropdown, or (None, None)."""
        emails = [a["email"] for a in load_accounts()]
        sel = account_combo.get().strip()
        if not sel or sel not in emails:
            return None, None
        for a in load_accounts():
            if a.get("email") == sel:
                return a.get("email") or None, a.get("password") or None
        return None, None

    def refresh_account_combo() -> None:
        accounts = load_accounts()
        emails = [a.get("email", "") for a in accounts]
        account_combo["values"] = emails
        if emails and not account_combo.get():
            account_combo.set(emails[0])
        elif not emails:
            account_combo.set("")

    def add_account_dialog() -> None:
        win = tk.Toplevel(root)
        win.title("Add eBay account")
        win.geometry("420x200")
        win.minsize(380, 180)
        win.configure(bg=background)
        win.transient(root)
        win.grab_set()
        f = ttk.Frame(win, padding=16)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="Email (eBay username):").grid(row=0, column=0, sticky="w", pady=(0, 4))
        email_var = tk.StringVar()
        ttk.Entry(f, textvariable=email_var, width=40).grid(row=1, column=0, sticky="ew", pady=(0, 8))
        ttk.Label(f, text="Password:").grid(row=2, column=0, sticky="w", pady=(0, 4))
        pass_var = tk.StringVar()
        ttk.Entry(f, textvariable=pass_var, width=40, show="*").grid(row=3, column=0, sticky="ew", pady=(0, 12))
        f.columnconfigure(0, weight=1)

        def on_save() -> None:
            email = email_var.get().strip()
            pwd = pass_var.get()
            if not email:
                messagebox.showwarning("Missing email", "Enter the eBay email/username.", parent=win)
                return
            accounts = load_accounts()
            if any((a.get("email") or "").strip() == email for a in accounts):
                messagebox.showwarning("Duplicate", "This email is already in the list.", parent=win)
                return
            accounts.append({"email": email, "password": pwd})
            save_accounts(accounts)
            refresh_account_combo()
            account_combo.set(email)
            win.destroy()

        btn_frame = ttk.Frame(f)
        btn_frame.grid(row=4, column=0, sticky="w", pady=(8, 0))
        ttk.Button(btn_frame, text="Save", style="Accent.TButton", command=on_save).pack(side="left")
        win.after(100, lambda: win.focus_set())

    def remove_account() -> None:
        sel = account_combo.get().strip()
        if not sel:
            messagebox.showinfo("No selection", "Select an account to remove.")
            return
        if not messagebox.askyesno("Remove account", f"Remove saved account '{sel}'? (Session data is kept.)", parent=root):
            return
        accounts = [a for a in load_accounts() if (a.get("email") or "").strip() != sel]
        save_accounts(accounts)
        refresh_account_combo()

    def do_login() -> None:
        email, password = get_selected_account()
        if not email or not password:
            messagebox.showerror("Select account", "Add an account and select it from the dropdown, or enter password.")
            return
        clear_result()
        set_status("Preparing login...")
        log_to_result(f"[1/3] Account: {email}")
        log_to_result("[2/3] Opening browser (this may take a moment)...")
        btn_login.config(state="disabled")

        def _run():
            try:
                from auth import login_interactive
                root.after(0, lambda: set_status("Opening browser..."))
                root.after(0, lambda: log_to_result("Launching Chromium..."))
                login_interactive(username=email, password=password)
                root.after(0, lambda: set_status("Login successful"))
                root.after(0, lambda: log_to_result("[3/3] Login successful. Session saved for this account."))
            except Exception as exc:
                LOG.exception("Login failed")
                err = str(exc).lower()
                if "executable doesn't exist" in err or "browser" in err or "chromium" in err or "playwright" in err:
                    msg = (
                        "Chromium browser was not found. The exe needs a bundled browser to open the login page.\n\n"
                        "Rebuild the app by running build_windows_ui.bat (it will bundle Chromium), "
                        "or copy the 'browser' folder next to the exe."
                    )
                    root.after(0, lambda: set_status("Error: Browser not found"))
                    root.after(0, lambda: log_to_result("ISSUE: Chromium not found. Cannot open login page."))
                    root.after(0, lambda: log_to_result("Fix: Rebuild with build_windows_ui.bat or copy 'browser' folder next to exe."))
                    root.after(0, lambda: messagebox.showerror("Browser not found", msg))
                else:
                    root.after(0, lambda: set_status(f"Error: {str(exc)[:50]}"))
                    root.after(0, lambda: log_to_result(f"ISSUE: {exc}"))
                    root.after(0, lambda: messagebox.showerror("Login failed", str(exc)))
            finally:
                root.after(0, lambda: btn_login.config(state="normal"))

        threading.Thread(target=_run, daemon=True).start()

    def do_sync() -> None:
        email, password = get_selected_account()
        if not email or not password:
            messagebox.showerror("Select account", "Select an eBay account from the dropdown (add one if needed).")
            return
        if not config.GOOGLE_SHEET_ID:
            messagebox.showerror("No sheet", "Set GOOGLE_SHEET_ID in .env.")
            return
        clear_result()
        set_status("Starting sync...")
        btn_sync.config(state="disabled")
        btn_sales.config(state="disabled")

        def _run():
            try:
                from scraper import fetch_orders
                from services import init_sheet_for_account, append_rows_to_sheet, sync_orders_to_sheet

                root.after(0, lambda: log_to_result(f"Account: {email}"))
                root.after(0, lambda: set_status("Preparing Google Sheet..."))

                ws_name = init_sheet_for_account(config.GOOGLE_SHEET_ID, email)
                root.after(0, lambda: log_to_result(f"Sheet tab '{ws_name}' ready (cleared + header written)."))

                total_synced = [0]

                def on_progress(msg: str) -> None:
                    root.after(0, lambda m=msg: log_to_result(m))
                    root.after(0, lambda m=msg: set_status(m))

                def on_page(page_num: int, rows) -> None:
                    count = len(rows)
                    root.after(0, lambda: set_status(
                        f"Writing page {page_num} ({count} orders) to sheet..."
                    ))
                    root.after(0, lambda: log_to_result(
                        f"  -> Syncing page {page_num} ({count} rows) to Google Sheet..."
                    ))
                    try:
                        append_rows_to_sheet(rows, config.GOOGLE_SHEET_ID, ws_name)
                        total_synced[0] += count
                        root.after(0, lambda: log_to_result(
                            f"  -> Page {page_num} synced OK. Sheet total: {total_synced[0]} rows."
                        ))
                    except Exception as e:
                        root.after(0, lambda: log_to_result(
                            f"  -> ERROR syncing page {page_num}: {e}"
                        ))

                root.after(0, lambda: log_to_result("Opening browser (visible window)..."))
                root.after(0, lambda: set_status("Opening browser..."))

                rows = fetch_orders(
                    username=email,
                    password=password,
                    headless=False,
                    progress_callback=on_progress,
                    page_callback=on_page,
                )

                if rows:
                    root.after(0, lambda: set_status("Reordering sheet (oldest first, newest last)..."))
                    root.after(0, lambda: log_to_result("Reordering sheet: oldest at top, newest at bottom..."))
                    sync_orders_to_sheet(list(reversed(rows)), config.GOOGLE_SHEET_ID, worksheet_name=ws_name)

                root.after(0, lambda: log_to_result(
                    f"\nFinished. {total_synced[0]} orders synced to Google Sheet (tab: {ws_name})."
                ))
                root.after(0, lambda: set_status(
                    f"Sync complete: {total_synced[0]} orders in sheet."
                ))

                url = google_sheet_url(config.GOOGLE_SHEET_ID)
                if url:
                    root.after(0, lambda: log_to_result(f"\nOpen sheet: {url}"))
            except Exception as exc:
                LOG.exception("Sync failed")
                err_msg = str(exc)
                root.after(0, lambda: set_status("Error: see log below"))
                root.after(0, lambda: log_to_result(f"ISSUE: {err_msg}"))
                root.after(0, lambda: messagebox.showerror("Sync failed", err_msg))
            finally:
                root.after(0, lambda: btn_sync.config(state="normal"))
                root.after(0, lambda: btn_sales.config(state="normal"))

        threading.Thread(target=_run, daemon=True).start()

    def do_sync_sales() -> None:
        email, password = get_selected_account()
        if not email or not password:
            messagebox.showerror("Select account", "Select an eBay account from the dropdown (add one if needed).")
            return
        if not config.GOOGLE_SHEET_ID:
            messagebox.showerror("No sheet", "Set GOOGLE_SHEET_ID in .env.")
            return
        clear_result()
        set_status("Starting sales sync...")
        btn_sales.config(state="disabled")
        btn_sync.config(state="disabled")

        def _run_sales():
            try:
                from scraper import fetch_sales
                from services import init_sheet_with_headers, sync_to_sheet_with_headers
                from utils.constants import SHEET_HEADERS_SALES

                root.after(0, lambda: log_to_result(f"Account: {email}"))
                root.after(0, lambda: set_status("Preparing sales sheet..."))
                ws_name = init_sheet_with_headers(
                    config.GOOGLE_SHEET_ID,
                    email + "_sales" if email else "Account_sales",
                    SHEET_HEADERS_SALES,
                )
                root.after(0, lambda: log_to_result(f"Sheet tab '{ws_name}' ready."))

                def on_progress(msg: str) -> None:
                    root.after(0, lambda m=msg: log_to_result(m))
                    root.after(0, lambda m=msg: set_status(m))

                root.after(0, lambda: log_to_result("Opening browser for seller orders..."))
                rows = fetch_sales(
                    username=email,
                    password=password,
                    headless=False,
                    progress_callback=on_progress,
                )

                if rows:
                    root.after(0, lambda: set_status("Writing sales to sheet..."))
                    root.after(0, lambda: log_to_result(f"Writing {len(rows)} sales rows to {ws_name}..."))
                    sync_to_sheet_with_headers(
                        list(reversed(rows)),
                        config.GOOGLE_SHEET_ID,
                        ws_name,
                        SHEET_HEADERS_SALES,
                    )
                root.after(0, lambda: log_to_result(f"Sales sync done. {len(rows)} rows in tab '{ws_name}'."))
                root.after(0, lambda: set_status(f"Sales sync complete: {len(rows)} rows."))
                url = google_sheet_url(config.GOOGLE_SHEET_ID)
                if url:
                    root.after(0, lambda: log_to_result(f"Open sheet: {url}"))
            except Exception as exc:
                LOG.exception("Sales sync failed")
                root.after(0, lambda: set_status("Error: see log below"))
                root.after(0, lambda: log_to_result(f"ISSUE: {exc}"))
                root.after(0, lambda: messagebox.showerror("Sales sync failed", str(exc)))
            finally:
                root.after(0, lambda: btn_sales.config(state="normal"))
                root.after(0, lambda: btn_sync.config(state="normal"))

        threading.Thread(target=_run_sales, daemon=True).start()

    # ===== Layout =====
    root_col = ttk.Frame(root, style="Background.TFrame", padding=16)
    root_col.pack(fill="both", expand=True)

    # Header
    header = ttk.Frame(root_col, style="Background.TFrame")
    header.pack(fill="x", pady=(0, 8))
    ttk.Label(header, text="eBay Purchase Tracker", style="Title.TLabel").pack(anchor="w")
    ttk.Label(
        header,
        text="Log in to eBay, scrape your purchase history, and sync it to a Google Sheet.",
        style="Subtitle.TLabel",
    ).pack(anchor="w", pady=(2, 0))

    # Top actions
    top_row = ttk.Frame(root_col, style="Background.TFrame")
    top_row.pack(fill="x", pady=(4, 10))
    ttk.Button(top_row, text="Open Google Sheet", style="Link.TButton", command=open_google_sheet, cursor="hand2").pack(side="right")
    ttk.Button(top_row, text="Need help?", style="Link.TButton", command=show_help, cursor="question_arrow").pack(side="right", padx=(0, 12))

    # Surface card
    card = ttk.Frame(root_col, style="Surface.TFrame", padding=16)
    card.pack(fill="both", expand=True)

    # Account selector row
    account_row = ttk.Frame(card, style="Surface.TFrame")
    account_row.grid(row=0, column=0, sticky="we", pady=(0, 8))
    ttk.Label(account_row, text="Account:", style="Section.TLabel").pack(side="left", padx=(0, 8))
    account_combo = ttk.Combobox(account_row, width=36, state="readonly")
    account_combo.pack(side="left", padx=(0, 8))
    ttk.Button(account_row, text="Add account", style="Link.TButton", command=add_account_dialog, cursor="hand2").pack(side="left", padx=(0, 4))
    ttk.Button(account_row, text="Remove", style="Link.TButton", command=remove_account, cursor="hand2").pack(side="left")
    account_row.columnconfigure(0, weight=0)

    # Action buttons row
    btn_frame = ttk.Frame(card, style="Surface.TFrame")
    btn_frame.grid(row=1, column=0, sticky="we", pady=(0, 12))

    btn_login = ttk.Button(btn_frame, text="Login to eBay", style="Accent.TButton", command=do_login, cursor="hand2")
    btn_login.pack(side="left", padx=(0, 8))

    btn_sync = ttk.Button(btn_frame, text="Sync Orders", style="Green.TButton", command=do_sync, cursor="hand2")
    btn_sync.pack(side="left", padx=(0, 8))

    btn_sales = ttk.Button(btn_frame, text="Sync Sales", style="Accent.TButton", command=do_sync_sales, cursor="hand2")
    btn_sales.pack(side="left", padx=(0, 8))

    ttk.Label(btn_frame, text="Select account above, then Login or Sync.", style="Status.TLabel").pack(side="left", padx=(16, 0))

    # Result / log area
    ttk.Label(card, text="Status", style="Section.TLabel").grid(row=2, column=0, sticky="w", pady=(4, 2))
    result_text = tk.Text(card, height=12, wrap="word", bg=surface, fg=text_primary, relief="flat", font=("Consolas", 10))
    result_text.grid(row=3, column=0, sticky="nsew")
    result_text.config(state="disabled")

    # One-line status bar (shows current step or last error)
    status_var = tk.StringVar(value="Ready. Select an account and click Login or Sync Orders.")
    status_frame = ttk.Frame(card, style="Surface.TFrame")
    status_frame.grid(row=4, column=0, sticky="we", pady=(8, 0))
    ttk.Label(status_frame, text="Current:", style="Status.TLabel").pack(side="left", padx=(0, 6))
    status_label = ttk.Label(status_frame, textvariable=status_var, style="Status.TLabel", foreground=text_primary)
    status_label.pack(side="left", fill="x", expand=True)
    status_frame.columnconfigure(1, weight=1)

    card.columnconfigure(0, weight=1)
    card.rowconfigure(3, weight=1)

    refresh_account_combo()
    root.mainloop()


if __name__ == "__main__":
    main()
