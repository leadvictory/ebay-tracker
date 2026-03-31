"""Helper utilities for eBay Purchase Tracker."""
from datetime import datetime
from typing import Any, Optional


def safe_str(value: Any, default: str = "") -> str:
    """Return string representation or default if None/empty."""
    if value is None:
        return default
    s = str(value).strip()
    return s if s else default


def parse_ebay_date(value: Optional[str]) -> Optional[str]:
    """Parse eBay date string to ISO date (YYYY-MM-DD) for sheets."""
    if not value:
        return None
    try:
        # eBay often returns ISO format or "YYYY-MM-DDTHH:MM:SS.SSSZ"
        if "T" in value:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        else:
            dt = datetime.strptime(value[:10], "%Y-%m-%d")
        return dt.strftime("%Y-%m-%d")
    except Exception:
        return value[:10] if len(value) >= 10 else value


def normalize_currency(value: Any) -> str:
    """Ensure currency value is a string suitable for sheets."""
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        return str(round(float(value), 2))
    return safe_str(value)


def google_sheet_url(sheet_id: str) -> str:
    """Return the open-in-browser URL for a Google Sheet."""
    if not (sheet_id or "").strip():
        return ""
    return f"https://docs.google.com/spreadsheets/d/{sheet_id.strip()}/edit"
