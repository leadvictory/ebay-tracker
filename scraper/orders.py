"""
Fetch buyer orders from eBay by scraping the purchase history page with Playwright.
Returns rows suitable for Google Sheets (one row per item).
Downloads item thumbnails to data/images/ and stores the relative path in the sheet.
Saves debug HTML dumps to data/logs/ on each scrape for troubleshooting.

Strategy: eBay's purchase history is client-side rendered.  The full order data
for the *first* page is embedded as JSON (PurchaseActivityCard objects) inside a
<script> block.  Pages 2+ are loaded via AJAX which only updates the rendered
DOM, so we fall back to DOM-based extraction after page 1.
"""
import hashlib
import html as html_lib
import json
import re
from typing import Any, Callable, Dict, List, Optional, Set

import requests
from playwright.sync_api import sync_playwright, Page

import config
from auth.ebay_login import get_logged_in_context
from utils import get_logger, normalize_currency
from utils.constants import SHEET_HEADERS

LOG = get_logger(__name__)

PURCHASE_HISTORY_URL = "https://www.ebay.com/mye/myebay/purchase"

ProgressCallback = Optional[Callable[[str], None]]
PageCallback = Optional[Callable[[int, List[Dict[str, Any]]], None]]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _extract_item_id_from_url(url: str) -> str:
    match = re.search(r"/itm/[^/]*/(\d+)", url)
    if match:
        return match.group(1)
    match = re.search(r"/itm/(\d+)", url)
    if match:
        return match.group(1)
    return ""


def _download_image_to_local(image_url: str, item_id: str) -> str:
    """Download image to data/images/. Returns relative path or empty string."""
    if not (image_url or "").strip().startswith("http"):
        return ""
    try:
        ext = ".jpg"
        for e, kw in [(".png", "png"), (".gif", "gif"), (".webp", "webp")]:
            if kw in image_url.lower():
                ext = e
                break

        base_name = re.sub(r"[^\w\-]", "", str(item_id))[:60] if item_id else hashlib.md5(image_url.encode()).hexdigest()[:12]
        base_name = base_name or "img"
        filename = f"{base_name}{ext}"
        path = config.IMAGES_DIR / filename

        resp = requests.get(
            image_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Accept": "image/webp,image/apng,image/*,*/*;q=0.8",
                "Referer": "https://www.ebay.com/",
            },
            timeout=15,
            stream=True,
        )
        resp.raise_for_status()
        ct = (resp.headers.get("Content-Type") or "").lower()
        if "png" in ct:
            ext = ".png"
        elif "gif" in ct:
            ext = ".gif"
        elif "webp" in ct:
            ext = ".webp"
        filename = f"{base_name}{ext}"
        path = config.IMAGES_DIR / filename

        with open(path, "wb") as f:
            for chunk in resp.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)
        return str(path.resolve())
    except Exception as e:
        LOG.debug("Image download failed %s: %s", image_url[:80], e)
        return ""


def _save_debug_html(page: Page, label: str) -> None:
    """Save the current page HTML to data/logs/ for debugging."""
    try:
        page_html = page.content()
        path = config.LOGS_DIR / f"debug_{label}.html"
        with open(path, "w", encoding="utf-8") as f:
            f.write(page_html)
        LOG.info("Saved debug HTML to %s (%s chars)", path, len(page_html))
    except Exception as e:
        LOG.debug("Failed to save debug HTML: %s", e)


def _decode_html_entities(text: str) -> str:
    """Decode HTML entities like &#x2f; &#x24; &amp; etc."""
    if not text:
        return text
    return html_lib.unescape(text)


def _format_date(raw: str) -> str:
    """Try to normalise an eBay date like 'Aug 18, 2025' -> '2025-08-18'."""
    from datetime import datetime
    for fmt in ("%b %d, %Y", "%b %d %Y", "%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw.strip().rstrip(","), fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return raw


TRACKABLE_STATUSES = {"Delivered", "Shipped", "In transit", "Tracking available", "Shipped (Untracked)"}


def _fetch_tracking_number(page: Page, order_detail_url: str) -> str:
    """
    Navigate to an order detail page and extract the shipping tracking number.
    Returns the tracking number string or empty string.
    """
    if not order_detail_url:
        return ""
    try:
        page.goto(order_detail_url, wait_until="domcontentloaded", timeout=30000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        page.wait_for_timeout(2000)

        tracking = page.evaluate(r"""
            () => {
                const body = document.body ? document.body.innerText : '';

                // eBay order detail shows: "Tracking details\nNumber\tESUS277494532"
                const m1 = body.match(/Number[\t ]+([A-Z0-9]{6,})/);
                if (m1) return m1[1];

                // "Tracking number: XXXX" or "Tracking #: XXXX"
                const m2 = body.match(/Tracking\s+(?:number|#)\s*[:\s]+([A-Z0-9]{6,})/i);
                if (m2) return m2[1];

                // Carrier-specific patterns (USPS, UPS, FedEx, etc.)
                const carriers = body.match(
                    /\b([A-Z]{2}US\d{9,}|ESUS\d{9,}|1Z[A-Z0-9]{16}|\d{15,22}|[A-Z]{2}\d{9}[A-Z]{2})\b/
                );
                if (carriers) return carriers[1];

                // Data attributes or special elements
                const trackEl = document.querySelector(
                    '[data-test-id="tracking-number"], .tracking-number, .trackingNumber');
                if (trackEl) {
                    const t = trackEl.textContent.trim();
                    if (t.length >= 6) return t;
                }

                return '';
            }
        """)
        return (tracking or "").strip()
    except Exception as e:
        LOG.debug("Failed to fetch tracking from %s: %s", order_detail_url[:60], e)
        return ""


# ---------------------------------------------------------------------------
# JSON-based extraction  (page 1 only -- embedded data is stale after AJAX nav)
# ---------------------------------------------------------------------------

def _extract_cards_from_html(page_html: str) -> List[Dict[str, Any]]:
    """
    Parse all PurchaseActivityCard JSON objects embedded in the page HTML.
    eBay embeds the full order data as JSON inside <script> blocks.
    """
    items: List[Dict[str, Any]] = []
    seen_ids: set = set()

    pos = 0
    while True:
        idx = page_html.find('{"_type":"PurchaseActivityCard"', pos)
        if idx < 0:
            break

        depth = 0
        end = idx
        for i in range(idx, min(len(page_html), idx + 80000)):
            if page_html[i] == "{":
                depth += 1
            elif page_html[i] == "}":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break

        pos = end
        try:
            card = json.loads(page_html[idx:end])
        except json.JSONDecodeError:
            continue

        status = ""
        for pm in card.get("primaryMessage", []):
            for sp in (pm.get("textSpans") or []):
                if sp:
                    status = (sp.get("text") or "").strip()

        order_date = ""
        looking_for_date = False
        for msg in card.get("secondaryMessage", []):
            for sp in (msg.get("textSpans") or []):
                if not sp:
                    continue
                t = (sp.get("text") or "").strip()
                if not t:
                    continue
                if "Order date" in t:
                    looking_for_date = True
                    continue
                if looking_for_date:
                    order_date = t
                    looking_for_date = False
                    continue
                if re.match(r"[A-Z][a-z]{2}\s+\d", t):
                    order_date = order_date or t

        order_detail_url = ""
        for action in card.get("actions", []):
            act = action.get("action") or {}
            if act.get("name") == "VIEW_ORDER_DETAILS":
                order_detail_url = act.get("URL", "")
                break

        for item_card in card.get("itemCards", []):
            listing_id = str(item_card.get("listingId", ""))
            myb = item_card.get("__myb") or {}
            order_id_card = myb.get("orderId", "")
            dedup_key = f"{listing_id}|{order_id_card}"
            if dedup_key in seen_ids:
                continue
            seen_ids.add(dedup_key)

            title_spans = (item_card.get("title") or {}).get("textSpans") or []
            title = ""
            for sp in title_spans:
                if sp:
                    title = _decode_html_entities((sp.get("text") or "").strip())
                    if title:
                        break
            if not title:
                title = f"Item {listing_id}" if listing_id else "Item"

            price_obj = (item_card.get("additionalPrice") or {}).get("value") or {}
            price_val = price_obj.get("value", 0)
            currency = price_obj.get("currency", "USD")

            image_data = item_card.get("image") or {}
            image_url = ""
            for img_key in ("URL", "src"):
                candidate = image_data.get(img_key, "")
                if candidate and "ebayimg" in candidate:
                    image_url = candidate
                    break
            if not image_url:
                image_url = (
                    (image_data.get("attributesModel") or {}).get("data-imgurl", "")
                    or image_data.get("URL", "")
                    or image_data.get("src", "")
                )
            if image_url and (not image_url.startswith("http") or "s_1x2.gif" in image_url):
                image_url = ""

            seller = ""
            for si in myb.get("sellerInfo", []):
                for sp in (si.get("textSpans") or []):
                    if sp:
                        t = (sp.get("text") or "").strip()
                        if t and "Sold by" not in t:
                            seller = t

            items.append({
                "listingId": listing_id,
                "title": title,
                "price": str(price_val) if price_val else "0.00",
                "currency": currency,
                "orderId": order_id_card,
                "orderDate": order_date,
                "status": status,
                "seller": seller,
                "imageUrl": image_url,
                "qty": "1",
                "orderDetailUrl": order_detail_url,
            })

    return items


# ---------------------------------------------------------------------------
# DOM-based extraction  (used for pages 2+ after AJAX pagination)
# ---------------------------------------------------------------------------

def _js_dom_extract(page: Page) -> List[Dict[str, Any]]:
    """
    Extract from rendered DOM.  Targets the real eBay classes that exist
    after the page has fully rendered (or after AJAX pagination updates).
    """
    return page.evaluate(r"""
        () => {
            const results = [];
            const seen = new Set();

            const cards = document.querySelectorAll('.m-order-card');
            cards.forEach(card => {
                let status = '';
                const statusEl = card.querySelector('.primary__item--item-text');
                if (statusEl) status = statusEl.textContent.trim();

                let orderDate = '';
                let orderNumber = '';
                const labels = card.querySelectorAll('.primary__item--item-text-label');
                labels.forEach(lbl => {
                    const lt = lbl.textContent.trim();
                    const next = lbl.nextElementSibling;
                    if (!next) return;
                    const val = next.textContent.trim();
                    if (lt.includes('Order date')) orderDate = val;
                    if (lt.includes('Order number')) orderNumber = val;
                });

                let orderDetailUrl = '';
                const detailLink = card.querySelector(
                    'a[data-action="VIEW_ORDER_DETAILS"], a[href*="order.ebay.com/ord/show"]');
                if (detailLink) orderDetailUrl = detailLink.href || detailLink.getAttribute('href') || '';

                const itemCards = card.querySelectorAll('.m-item-card');
                itemCards.forEach(ic => {
                    const titleEl = ic.querySelector('.title-heading a, h3 a');
                    if (!titleEl) return;
                    const title = titleEl.textContent.trim();
                    const href = titleEl.href || titleEl.getAttribute('href') || '';
                    const idMatch = href.match(/\/itm\/(\d+)/);
                    const itemId = idMatch ? idMatch[1] : '';
                    const key = itemId + '|' + orderNumber;
                    if (seen.has(key)) return;
                    seen.add(key);

                    let price = '0.00';
                    const priceEl = ic.querySelector(
                        '.container-item-col__info-item-info-additionalPrice span');
                    if (priceEl) {
                        const m = priceEl.textContent.match(/[\d,.]+/);
                        if (m) price = m[0].replace(/,/g, '');
                    }

                    let seller = '';
                    const sellerEl = ic.querySelector(
                        '.container-item-col__info-item-info-sellerInfo');
                    if (sellerEl) {
                        const t = sellerEl.textContent.replace(/Sold by:?\s*/i, '').trim();
                        if (t) seller = t;
                    }

                    let imageUrl = '';
                    const imgEl = ic.querySelector('.container-item-col-img img');
                    if (imgEl) {
                        const src = imgEl.getAttribute('data-imgurl')
                                 || imgEl.getAttribute('src') || '';
                        if (src && src.includes('ebayimg')) imageUrl = src;
                    }

                    results.push({
                        title, listingId: itemId, price, orderId: orderNumber,
                        orderDate, status, seller, imageUrl, qty: '1',
                        currency: 'USD', orderDetailUrl
                    });
                });
            });

            return results;
        }
    """)


# ---------------------------------------------------------------------------
# Page-level orchestration
# ---------------------------------------------------------------------------

def _wait_for_purchase_data(page: Page) -> bool:
    """Wait until either embedded JSON data or rendered order cards are present."""
    try:
        page.wait_for_load_state("networkidle", timeout=20000)
    except Exception:
        try:
            page.wait_for_load_state("domcontentloaded", timeout=15000)
        except Exception:
            pass

    page.wait_for_timeout(3000)

    for attempt in range(25):
        has_json = page.evaluate(
            "() => document.documentElement.innerHTML.includes('PurchaseActivityCard')"
        )
        if has_json:
            LOG.info("Embedded order JSON detected on attempt %s.", attempt + 1)
            return True

        has_cards = page.locator(".m-order-card, .m-item-card").count() > 0
        if has_cards:
            LOG.info("Rendered order cards detected on attempt %s.", attempt + 1)
            return True

        page.wait_for_timeout(1000)

    LOG.warning("No purchase data detected after waiting.")
    return True


def _wait_for_page_change(page: Page, expected_page: int) -> bool:
    """After clicking a pagination button, wait for eBay to update the DOM."""
    for _ in range(20):
        page.wait_for_timeout(500)
        current_btn = page.locator("button[aria-current='page']")
        if current_btn.count() > 0:
            txt = (current_btn.first.text_content() or "").strip()
            if txt == str(expected_page):
                LOG.info("Page indicator updated to %s.", expected_page)
                page.wait_for_timeout(2000)
                return True
    LOG.warning("Page indicator did not update to %s.", expected_page)
    return False


def _items_to_rows(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Convert raw extracted items to sheet-ready row dicts, downloading images."""
    rows: List[Dict[str, Any]] = []
    for item in items:
        item_id = (item.get("listingId") or "").strip()
        title = (item.get("title") or "").strip() or (f"Item {item_id}" if item_id else "Item")
        price_str = item.get("price", "0.00")
        qty = item.get("qty", "1") or "1"
        order_number = (item.get("orderId") or "").strip()
        order_date_raw = (item.get("orderDate") or "").strip()
        status = (item.get("status") or "").strip()
        seller = (item.get("seller") or "").strip()
        image_url = (item.get("imageUrl") or "").strip()
        currency = (item.get("currency") or "USD").strip()

        order_date = _format_date(order_date_raw) if order_date_raw else ""

        try:
            total = str(round(float(price_str.replace(",", "")) * int(qty), 2))
        except (ValueError, TypeError):
            total = price_str

        image_path = _download_image_to_local(image_url, item_id) if image_url else ""
        order_detail_url = (item.get("orderDetailUrl") or "").strip()

        rows.append({
            SHEET_HEADERS[0]: order_number,
            SHEET_HEADERS[1]: order_date,
            SHEET_HEADERS[2]: item_id,
            SHEET_HEADERS[3]: title,
            SHEET_HEADERS[4]: qty,
            SHEET_HEADERS[5]: normalize_currency(price_str),
            SHEET_HEADERS[6]: normalize_currency(total),
            SHEET_HEADERS[7]: currency,
            SHEET_HEADERS[8]: status,
            SHEET_HEADERS[9]: seller,
            SHEET_HEADERS[10]: image_path,
            SHEET_HEADERS[11]: "",
            "_orderDetailUrl": order_detail_url,
        })

    return rows


def _scrape_page(
    page: Page,
    page_num: int,
    global_seen: Set[str],
    progress: ProgressCallback = None,
) -> List[Dict[str, Any]]:
    """Extract all NEW order items from the current page (skips already-seen items)."""
    _save_debug_html(page, f"page{page_num}")

    page_html = ""
    for attempt in range(3):
        try:
            page_html = page.content()
            break
        except Exception as e:
            LOG.warning("page.content() failed (attempt %s): %s", attempt + 1, e)
            page.wait_for_timeout(2000)

    raw_items = _extract_cards_from_html(page_html) if page_html else []
    method = "JSON"

    new_items = _filter_new(raw_items, global_seen)

    if not new_items:
        raw_items = _js_dom_extract(page)
        method = "DOM"
        new_items = _filter_new(raw_items, global_seen)

    msg = (
        f"Page {page_num}: {method} extracted {len(new_items)} new orders."
    )
    LOG.info(msg)
    if progress:
        progress(msg)

    return _items_to_rows(new_items)


def _filter_new(raw_items: List[Dict[str, Any]], global_seen: Set[str]) -> List[Dict[str, Any]]:
    """Keep only items not yet seen, updating global_seen in place."""
    new = []
    for item in raw_items:
        lid = (item.get("listingId") or "").strip()
        oid = (item.get("orderId") or "").strip()
        key = f"{lid}|{oid}"
        if key in global_seen:
            continue
        global_seen.add(key)
        new.append(item)
    return new


# ---------------------------------------------------------------------------
# Pagination
# ---------------------------------------------------------------------------

def _go_to_next_page(page: Page, current_page: int) -> bool:
    """
    Click the next-page button.  eBay purchase history uses <button> elements
    for pagination (not <a> links).  Selectors based on real DOM analysis.
    """
    next_num = current_page + 1

    # 1) Try the dedicated "Next" arrow button
    next_btn = page.locator("button.pagination__next")
    if next_btn.count() > 0:
        btn = next_btn.first
        if btn.is_visible() and btn.get_attribute("aria-disabled") != "true":
            try:
                btn.click()
                if _wait_for_page_change(page, next_num):
                    LOG.info("Navigated to page %s via Next button.", next_num)
                    return True
                page.wait_for_timeout(3000)
                return True
            except Exception as e:
                LOG.debug("pagination__next click failed: %s", e)

    # 2) Try numbered page buttons
    numbered = page.locator(f"button.pagination__item:has-text('{next_num}')")
    if numbered.count() > 0 and numbered.first.is_visible():
        try:
            numbered.first.click()
            if _wait_for_page_change(page, next_num):
                LOG.info("Navigated to page %s via numbered button.", next_num)
                return True
            page.wait_for_timeout(3000)
            return True
        except Exception as e:
            LOG.debug("Numbered page click failed: %s", e)

    # 3) Broader fallback
    fallback = page.locator("button[aria-label='Next page']")
    if fallback.count() > 0:
        btn = fallback.first
        if btn.is_visible() and btn.get_attribute("aria-disabled") != "true":
            try:
                btn.click()
                page.wait_for_timeout(4000)
                return True
            except Exception as e:
                LOG.debug("aria-label next click failed: %s", e)

    return False


def _navigate_all_pages(
    page: Page,
    progress: ProgressCallback = None,
    page_callback: PageCallback = None,
) -> List[Dict[str, Any]]:
    all_rows: List[Dict[str, Any]] = []
    global_seen: Set[str] = set()
    page_num = 1
    max_pages = 50
    consecutive_empty = 0

    while page_num <= max_pages:
        if progress:
            progress(f"Scraping page {page_num}...")
        LOG.info("=== Scraping purchase history page %s ===", page_num)

        rows = _scrape_page(page, page_num, global_seen, progress)

        if rows:
            consecutive_empty = 0
            all_rows.extend(rows)
            if progress:
                progress(f"Page {page_num}: {len(rows)} new orders. Downloading images...")
            if page_callback:
                page_callback(page_num, rows)
            if progress:
                progress(
                    f"Page {page_num} done. {len(rows)} orders saved. "
                    f"Total so far: {len(all_rows)}."
                )
        else:
            consecutive_empty += 1
            if progress:
                progress(f"Page {page_num}: 0 new orders.")

        if consecutive_empty >= 2:
            LOG.info("Two consecutive pages with 0 new items -- stopping.")
            if progress:
                progress("No more new orders found. Stopping pagination.")
            break

        if not _go_to_next_page(page, page_num):
            LOG.info("No more pages after page %s.", page_num)
            if progress:
                progress(f"Reached last page ({page_num}).")
            break

        page_num += 1

    return all_rows


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def fetch_orders(
    username: Optional[str] = None,
    password: Optional[str] = None,
    headless: bool = False,
    progress_callback: ProgressCallback = None,
    page_callback: PageCallback = None,
) -> List[Dict[str, Any]]:
    """
    Scrape eBay purchase history and return rows for Google Sheets.

    progress_callback(msg: str)  -- called with human-readable status messages.
    page_callback(page_num, rows) -- called after each page with that page's rows
                                     (useful for per-page Google Sheets sync).
    """
    pc = progress_callback

    if pc:
        pc("Launching browser...")
    with sync_playwright() as pw:
        context = get_logged_in_context(
            pw, username=username, password=password, headless=headless
        )
        page = context.pages[0] if context.pages else context.new_page()

        if pc:
            pc("Navigating to eBay purchase history...")
        LOG.info("Navigating to purchase history: %s", PURCHASE_HISTORY_URL)
        page.goto(PURCHASE_HISTORY_URL, wait_until="domcontentloaded", timeout=config.REQUEST_TIMEOUT)

        if pc:
            pc("Waiting for purchase data to load...")
        _wait_for_purchase_data(page)

        all_rows = _navigate_all_pages(page, progress=pc, page_callback=page_callback)

        trackable = [
            (i, row) for i, row in enumerate(all_rows)
            if row.get("_orderDetailUrl")
            and any(s.lower() in (row.get(SHEET_HEADERS[8]) or "").lower() for s in TRACKABLE_STATUSES)
        ]

        if trackable:
            total_trackable = len(trackable)
            if pc:
                pc(f"Fetching tracking numbers for {total_trackable} orders...")
            LOG.info("Fetching tracking numbers for %s orders.", total_trackable)

            for idx, (row_idx, row) in enumerate(trackable, 1):
                if pc:
                    pc(f"Fetching tracking {idx}/{total_trackable}...")
                tracking = _fetch_tracking_number(page, row["_orderDetailUrl"])
                if tracking:
                    all_rows[row_idx][SHEET_HEADERS[11]] = tracking
                    LOG.info("Tracking for row %s: %s", row_idx, tracking)
                else:
                    LOG.debug("No tracking found for row %s", row_idx)

        for row in all_rows:
            row.pop("_orderDetailUrl", None)

        context.close()

    if pc:
        pc(f"Done! Total orders scraped: {len(all_rows)}.")
    LOG.info("Total orders scraped: %s", len(all_rows))
    return all_rows
