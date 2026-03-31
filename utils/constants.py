"""Shared constants for eBay Purchase Tracker."""

# Google Sheets
SHEETS_SCOPES = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive.file"]

# Sheet columns (order must match header row)
SHEET_HEADERS = [
    "Order ID",
    "Order Date",
    "Item ID",
    "Title",
    "Quantity",
    "Unit Price",
    "Total Price",
    "Currency",
    "Status",
    "Seller",
    "Image Path",
    "Tracking #",
]

# Sales (seller orders) sheet columns
SHEET_HEADERS_SALES = [
    "Order ID",
    "Order Date",
    "Item ID",
    "Title",
    "Quantity",
    "Unit Price",
    "Total Price",
    "Currency",
    "Status",
    "Buyer Username",
    "Buyer Name",
    "Shipping Address",
    "Buyer Phone",
    "Tracking #",
    "Image Path",
]
