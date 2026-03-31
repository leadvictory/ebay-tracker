"""
Sync order rows to Google Sheets using a service account.
Expects GOOGLE_CREDENTIALS_PATH (JSON key file) and GOOGLE_SHEET_ID.
"""
from pathlib import Path
from typing import Any, Dict, List, Optional

import config
from utils import get_logger
from utils.constants import SHEET_HEADERS, SHEET_HEADERS_SALES

LOG = get_logger(__name__)


def _get_sheets_service():
    """Build Google Sheets API service from service account credentials."""
    from google.oauth2 import service_account
    from googleapiclient.discovery import build

    path = Path(config.GOOGLE_CREDENTIALS_PATH).resolve()
    if not path.exists():
        raise FileNotFoundError(
            f"Google credentials not found at {path}. "
            "Set GOOGLE_CREDENTIALS_PATH and use a service account JSON key."
        )
    creds = service_account.Credentials.from_service_account_file(
        str(path),
        scopes=["https://www.googleapis.com/auth/spreadsheets"],
    )
    return build("sheets", "v4", credentials=creds)


def _rows_to_values(rows: List[Dict[str, Any]], headers: List[str] = None) -> List[List[Any]]:
    """Convert list of header-keyed dicts to list of lists in header order (default SHEET_HEADERS).
    Sanitizes cell values so that strings starting with =, +, -, @ are prefixed with '
    to prevent Google Sheets from interpreting them as formulas (which causes #ERROR! e.g. for phone numbers).
    """
    h = headers if headers is not None else SHEET_HEADERS

    def sanitize_cell(val: Any) -> Any:
        if val is None:
            return ""
        s = str(val).strip()
        if s and s[0] in ("=", "+", "-", "@"):
            return "'" + s
        return val

    return [[sanitize_cell(row.get(header, "")) for header in h] for row in rows]


def _sanitize_worksheet_title(title: str) -> str:
    """
    Sanitize a worksheet title so it is valid for Google Sheets.
    Used to turn an email/username into a safe sheet tab name.
    """
    cleaned = (title or "").strip() or "Account"
    # Replace characters that are invalid or problematic in sheet names
    for ch in r'@\]:[*/?\\"':
        cleaned = cleaned.replace(ch, "_")
    return cleaned[:80]


def _sheet_range(sheet_title: str, a1_range: str) -> str:
    """Build a range string with sheet title quoted for the API (handles special chars)."""
    escaped = (sheet_title or "").replace("'", "''")
    return f"'{escaped}'!{a1_range}"


def _ensure_worksheet(spreadsheet, sheet_id: str, title: str) -> None:
    """Ensure a worksheet with the given title exists in the spreadsheet. Creates it if missing."""
    try:
        meta = spreadsheet.get(spreadsheetId=sheet_id, includeGridData=False).execute()
    except Exception:
        LOG.exception("Failed to get spreadsheet metadata")
        raise
    for s in meta.get("sheets", []):
        props = s.get("properties", {})
        if props.get("title") == title:
            return
    try:
        body = {"requests": [{"addSheet": {"properties": {"title": title}}}]}
        spreadsheet.batchUpdate(spreadsheetId=sheet_id, body=body).execute()
        LOG.info("Created new worksheet '%s' in spreadsheet %s.", title, sheet_id)
    except Exception:
        LOG.exception("Failed to create worksheet '%s'", title)
        raise


def sync_orders_to_sheet(rows: List[Dict[str, Any]], sheet_id: str, worksheet_name: Optional[str] = None) -> None:
    """
    Replace worksheet content with header row + data rows.

    By default writes to 'Sheet1'. For multiple accounts, pass worksheet_name
    (e.g. the eBay email/username) so each account gets its own tab.
    """
    if not sheet_id.strip():
        raise ValueError("GOOGLE_SHEET_ID is not set")
    service = _get_sheets_service()
    sheet = service.spreadsheets()

    name = _sanitize_worksheet_title(worksheet_name or "Sheet1")
    _ensure_worksheet(sheet, sheet_id, name)

    values = [SHEET_HEADERS] + _rows_to_values(rows)
    body = {"values": values}
    num_rows = len(values)
    num_cols = len(SHEET_HEADERS)
    end_col = chr(ord("A") + num_cols - 1) if num_cols <= 26 else "L"
    range_name = _sheet_range(name, f"A1:{end_col}{num_rows}")
    sheet.values().update(
        spreadsheetId=sheet_id,
        range=range_name,
        valueInputOption="USER_ENTERED",
        body=body,
    ).execute()
    LOG.info(
        "Updated worksheet '%s' in sheet %s with %s rows (including header).",
        name,
        sheet_id,
        len(values),
    )


def append_orders_to_sheet(rows: List[Dict[str, Any]], sheet_id: str, worksheet_name: Optional[str] = None) -> None:
    """
    Append data rows to the worksheet. Assumes first row is already the header.
    """
    if not sheet_id.strip():
        raise ValueError("GOOGLE_SHEET_ID is not set")
    if not rows:
        LOG.info("No rows to append.")
        return
    service = _get_sheets_service()
    sheet = service.spreadsheets()

    name = _sanitize_worksheet_title(worksheet_name or "Sheet1")
    _ensure_worksheet(sheet, sheet_id, name)

    values = _rows_to_values(rows)
    body = {"values": values}
    range_name = _sheet_range(name, "A:A")
    sheet.values().append(
        spreadsheetId=sheet_id,
        range=range_name,
        valueInputOption="USER_ENTERED",
        insertDataOption="INSERT_ROWS",
        body=body,
    ).execute()
    LOG.info("Appended %s rows to worksheet '%s' in sheet %s.", len(values), name, sheet_id)


def sync_orders_for_account(rows: List[Dict[str, Any]], sheet_id: str, account_label: Optional[str]) -> None:
    """
    Convenience helper: write orders to a worksheet named after the eBay account.

    Example: if account_label is 'user@example.com', orders go to a tab
    'user_example.com' (sanitized to be Sheets-safe) in the same spreadsheet.
    """
    name = _sanitize_worksheet_title(account_label or "Sheet1")
    sync_orders_to_sheet(rows, sheet_id, worksheet_name=name)


# ---------------------------------------------------------------------------
# Incremental (per-page) sync helpers
# ---------------------------------------------------------------------------

def init_sheet_for_account(sheet_id: str, account_label: Optional[str]) -> str:
    """
    Prepare a worksheet for incremental writing: create it if needed,
    clear existing data, and write the header row.
    Returns the sanitized worksheet name.
    """
    if not sheet_id.strip():
        raise ValueError("GOOGLE_SHEET_ID is not set")
    service = _get_sheets_service()
    sheet = service.spreadsheets()
    name = _sanitize_worksheet_title(account_label or "Sheet1")
    _ensure_worksheet(sheet, sheet_id, name)

    num_cols = len(SHEET_HEADERS)
    end_col = chr(ord("A") + num_cols - 1) if num_cols <= 26 else "L"
    clear_range = _sheet_range(name, f"A1:{end_col}10000")
    sheet.values().clear(spreadsheetId=sheet_id, range=clear_range, body={}).execute()

    header_range = _sheet_range(name, f"A1:{end_col}1")
    sheet.values().update(
        spreadsheetId=sheet_id,
        range=header_range,
        valueInputOption="USER_ENTERED",
        body={"values": [SHEET_HEADERS]},
    ).execute()
    LOG.info("Initialised worksheet '%s' with header row.", name)
    return name


def append_rows_to_sheet(rows: List[Dict[str, Any]], sheet_id: str, worksheet_name: str) -> None:
    """Append rows to an already-initialised worksheet (header must exist)."""
    if not rows:
        return
    if not sheet_id.strip():
        raise ValueError("GOOGLE_SHEET_ID is not set")
    service = _get_sheets_service()
    sheet = service.spreadsheets()
    values = _rows_to_values(rows)
    range_name = _sheet_range(worksheet_name, "A:A")
    sheet.values().append(
        spreadsheetId=sheet_id,
        range=range_name,
        valueInputOption="USER_ENTERED",
        insertDataOption="INSERT_ROWS",
        body={"values": values},
    ).execute()
    LOG.info("Appended %s rows to '%s'.", len(values), worksheet_name)


# ---------------------------------------------------------------------------
# Sales worksheet (custom headers)
# ---------------------------------------------------------------------------

def init_sheet_with_headers(sheet_id: str, worksheet_name: str, headers: List[str]) -> str:
    """
    Create or clear a worksheet and write the given header row.
    Returns the sanitized worksheet name.
    """
    if not sheet_id.strip():
        raise ValueError("GOOGLE_SHEET_ID is not set")
    service = _get_sheets_service()
    sheet = service.spreadsheets()
    name = _sanitize_worksheet_title(worksheet_name)
    _ensure_worksheet(sheet, sheet_id, name)

    num_cols = len(headers)
    end_col = chr(ord("A") + num_cols - 1) if num_cols <= 26 else "N"
    clear_range = _sheet_range(name, f"A1:{end_col}10000")
    sheet.values().clear(spreadsheetId=sheet_id, range=clear_range, body={}).execute()

    header_range = _sheet_range(name, f"A1:{end_col}1")
    sheet.values().update(
        spreadsheetId=sheet_id,
        range=header_range,
        valueInputOption="USER_ENTERED",
        body={"values": [headers]},
    ).execute()
    LOG.info("Initialised worksheet '%s' with %s columns.", name, num_cols)
    return name


def sync_to_sheet_with_headers(
    rows: List[Dict[str, Any]],
    sheet_id: str,
    worksheet_name: str,
    headers: List[str],
) -> None:
    """Replace worksheet content with header row + data rows using the given headers."""
    if not sheet_id.strip():
        raise ValueError("GOOGLE_SHEET_ID is not set")
    service = _get_sheets_service()
    sheet = service.spreadsheets()
    name = _sanitize_worksheet_title(worksheet_name)
    _ensure_worksheet(sheet, sheet_id, name)

    values = [headers] + _rows_to_values(rows, headers)
    num_rows = len(values)
    num_cols = len(headers)
    end_col = chr(ord("A") + num_cols - 1) if num_cols <= 26 else "N"
    range_name = _sheet_range(name, f"A1:{end_col}{num_rows}")
    sheet.values().update(
        spreadsheetId=sheet_id,
        range=range_name,
        valueInputOption="USER_ENTERED",
        body={"values": values},
    ).execute()
    LOG.info("Updated worksheet '%s' with %s rows (including header).", name, num_rows)
