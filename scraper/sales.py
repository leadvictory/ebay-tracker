"""
Fetch seller orders (sales) from eBay by scraping My eBay > Selling > Orders.
Creates rows for Google Sheets with order details and buyer info.
Saves debug HTML to data/logs/ for troubleshooting.
"""
import html as html_lib
import json
import re
from typing import Any, Callable, Dict, List, Optional, Set

import requests
from playwright.sync_api import sync_playwright, Page

import config
from auth.ebay_login import get_logged_in_context
from utils import get_logger, normalize_currency
from utils.constants import SHEET_HEADERS_SALES

LOG = get_logger(__name__)

SELLER_ORDERS_URL = "https://www.ebay.com/sh/ord/?filter=status:ALL_ORDERS"

ProgressCallback = Optional[Callable[[str], None]]
PageCallback = Optional[Callable[[int, List[Dict[str, Any]]], None]]


def _format_date(raw: str) -> str:
    """Normalise date like 'Aug 18, 2025' -> '2025-08-18'."""
    from datetime import datetime
    if not (raw or "").strip():
        return ""
    for fmt in ("%b %d, %Y", "%b %d %Y", "%m/%d/%Y", "%Y-%m-%d", "%d %b %Y"):
        try:
            return datetime.strptime(raw.strip().rstrip(","), fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return raw.strip()


def _decode_html_entities(text: str) -> str:
    if not text:
        return text
    return html_lib.unescape(text)


def _download_image_to_local(image_url: str, item_id: str) -> str:
    """Download image to data/images/. Returns absolute path or empty string."""
    if not (image_url or "").strip().startswith("http"):
        return ""
    try:
        import hashlib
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
        LOG.debug("Image download failed %s: %s", (image_url or "")[:80], e)
        return ""


def _save_debug_html(page: Page, label: str) -> None:
    try:
        page_html = page.content()
        path = config.LOGS_DIR / f"debug_sales_{label}.html"
        with open(path, "w", encoding="utf-8") as f:
            f.write(page_html)
        LOG.info("Saved debug HTML to %s (%s chars)", path, len(page_html))
    except Exception as e:
        LOG.debug("Failed to save debug HTML: %s", e)


SELLER_ORDER_DETAIL_BASE = "https://www.ebay.com/mesh/ord/details?mode=SH&orderid={order_id}&source=Orders"


def _fetch_buyer_details_from_order_detail(page: Page, order_id: str) -> Dict[str, str]:
    """
    Open the seller order detail page for the given order_id and extract
    buyer name, full shipping address, phone, tracking number, and item image URL.
    Returns dict with keys buyerUsername, buyerName, shippingAddress, buyerPhone,
    trackingNumber, imageUrl.
    """
    out: Dict[str, str] = {
        "buyerUsername": "",
        "buyerName": "",
        "shippingAddress": "",
        "buyerPhone": "",
        "trackingNumber": "",
        "imageUrl": "",
    }
    if not (order_id or "").strip():
        return out
    url = SELLER_ORDER_DETAIL_BASE.format(order_id=order_id.strip())
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        page.wait_for_timeout(2000)

        result = page.evaluate(r"""
            () => {
                const body = document.body ? document.body.innerText : '';
                const html = document.documentElement ? document.documentElement.outerHTML : '';

                let buyerName = '';
                let shippingAddress = '';
                let buyerPhone = '';
                let trackingNumber = '';
                let imageUrl = '';

                // Tracking: same patterns as purchase order detail
                const m1 = body.match(/Number[\t ]+([A-Z0-9]{6,})/);
                if (m1) trackingNumber = m1[1];
                if (!trackingNumber) {
                    const m2 = body.match(/Tracking\s+(?:number|#)\s*[:\s]+([A-Z0-9]{6,})/i);
                    if (m2) trackingNumber = m2[1];
                }
                if (!trackingNumber) {
                    const carriers = body.match(/\b([A-Z]{2}US\d{9,}|ESUS\d{9,}|1Z[A-Z0-9]{16}|\d{15,22}|[A-Z]{2}\d{9}[A-Z]{2})\b/);
                    if (carriers) trackingNumber = carriers[1];
                }
                const trackEl = document.querySelector('[data-test-id="tracking-number"], .tracking-number, .trackingNumber');
                if (trackEl && trackEl.textContent.trim().length >= 6) trackingNumber = trackEl.textContent.trim();

                // First item image (ebayimg)
                const imgs = document.querySelectorAll('img[src*="ebayimg"]');
                for (let i = 0; i < imgs.length; i++) {
                    const src = (imgs[i].src || '').trim();
                    if (src && src.indexOf('ebayimg') >= 0 && src.indexOf('s_1x2.gif') < 0) {
                        imageUrl = src;
                        break;
                    }
                }

                // Try embedded JSON: fullName, contactPhone, recipientName, address fields
                const nameRe = /"(?:fullName|recipientName|buyerName)"\s*:\s*"([^"]+)"/g;
                let m;
                while ((m = nameRe.exec(html)) !== null && !buyerName) buyerName = m[1].replace(/\\u0020/g, ' ').trim();
                const phoneRe = /"(?:contactPhone|phone)"\s*:\s*"([^"]+)"/g;
                while ((m = phoneRe.exec(html)) !== null && !buyerPhone) buyerPhone = m[1].replace(/\\u0020/g, ' ').trim();
                const addrParts = [];
                for (const key of ['addressLine1','street1','city','stateOrProvince','postalCode','country']) {
                    const re = new RegExp('"' + key + '"\\s*:\\s*"([^"]+)"');
                    const ma = html.match(re);
                    if (ma) addrParts.push(ma[1].replace(/\\u0020/g, ' ').trim());
                }
                if (addrParts.length) shippingAddress = addrParts.join(', ');

                // Visible labels: "Ship to", "Phone"
                if (!shippingAddress || !buyerName) {
                    const shipToMatch = body.match(/Ship\s+to\s*[\n:]+([^\n]+(?:\n[^\n]+){0,8})/i);
                    if (shipToMatch) {
                        const block = shipToMatch[1].replace(/\t/g, ' ').trim();
                        if (!shippingAddress) shippingAddress = block.split(/\n/).map(s => s.trim()).filter(Boolean).join(', ');
                        if (!buyerName) { const first = block.split(/\n/)[0].trim(); if (first && first.length < 100) buyerName = first; }
                    }
                }
                if (!buyerPhone) {
                    const ph = body.match(/Phone\s*[:\s]+([+\d\s\-()]{7,})/i) || body.match(/Contact\s+phone\s*[:\s]+([+\d\s\-()]+)/i);
                    if (ph) buyerPhone = ph[1].trim();
                }

                return { buyerName, shippingAddress, buyerPhone, trackingNumber, imageUrl };
            }
        """)
        if result:
            out["buyerName"] = (result.get("buyerName") or "").strip()
            out["shippingAddress"] = (result.get("shippingAddress") or "").strip()
            out["buyerPhone"] = (result.get("buyerPhone") or "").strip()
            out["trackingNumber"] = (result.get("trackingNumber") or "").strip()
            out["imageUrl"] = (result.get("imageUrl") or "").strip()
    except Exception as e:
        LOG.debug("Failed to fetch buyer details for order %s: %s", order_id[:20], e)
    return out


def _skip_string(html: str, i: int) -> int:
    """If i is on a quote, return index after the string; else return i."""
    if i >= len(html):
        return i
    q = html[i]
    if q != '"' and q != "'":
        return i
    i += 1
    while i < len(html):
        if html[i] == "\\":
            i += 2
            continue
        if html[i] == q:
            return i + 1
        i += 1
    return len(html)


def _extract_orders_members_array(html: str) -> str:
    """Extract the JSON array string for orders.members (Grid)."""
    idx = html.find('"members":[', html.find('"orders":'))
    if idx < 0:
        idx = html.find('"members": [')
    if idx < 0:
        return ""
    idx = html.find("[", idx)
    if idx < 0:
        return ""
    start = idx
    depth = 0
    i = idx
    while i < len(html):
        c = html[i]
        if c in ('"', "'"):
            i = _skip_string(html, i)
            continue
        if c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                return html[start : i + 1]
        i += 1
    return ""


def _extract_order_objects(members_arr: str) -> List[Dict[str, Any]]:
    """Parse members array JSON; return list of order dicts."""
    try:
        return json.loads(members_arr)
    except json.JSONDecodeError:
        pass
    orders = []
    i = 0
    while i < len(members_arr):
        idx = members_arr.find('{"orderId"', i)
        if idx < 0:
            break
        depth = 0
        j = idx
        while j < len(members_arr):
            c = members_arr[j]
            if c in ('"', "'"):
                j = _skip_string(members_arr, j)
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    try:
                        orders.append(json.loads(members_arr[idx : j + 1]))
                    except json.JSONDecodeError:
                        pass
                    break
            j += 1
        i = idx + 1
    return orders


def _text_from_spans(obj: Any) -> str:
    """Get first text from textSpans or direct text."""
    if not obj:
        return ""
    if isinstance(obj, str):
        return obj.strip()
    if isinstance(obj, dict):
        for sp in obj.get("textSpans") or []:
            if isinstance(sp, dict) and sp.get("text"):
                return (sp["text"] or "").strip()
        if obj.get("text"):
            return str(obj["text"]).strip()
    return ""


def _extract_sales_from_orders_members(page_html: str) -> List[Dict[str, Any]]:
    """
    Extract seller orders from the embedded Grid orders.members array.
    """
    import re
    items: List[Dict[str, Any]] = []
    seen: Set[str] = set()

    members_str = _extract_orders_members_array(page_html)
    if not members_str:
        return items

    orders = _extract_order_objects(members_str)
    for order in orders:
        if not isinstance(order, dict):
            continue
        order_id = (order.get("orderId") or "").strip()
        if not order_id:
            continue

        order_date = _text_from_spans(order.get("creationDate")) or _text_from_spans(order.get("paidDate")) or ""
        status = _text_from_spans(order.get("orderStatus")) or ""
        total_price_text = _text_from_spans(order.get("displayTotalPrice")) or ""
        total_qty_text = _text_from_spans(order.get("totalQuantity")) or "1"
        try:
            total_qty = int(total_qty_text.replace(",", "").strip()) or 1
        except (ValueError, TypeError):
            total_qty = 1

        price_match = re.search(r"[\d,.]+", total_price_text)
        order_total = float(price_match.group(0).replace(",", "")) if price_match else 0.0

        line_items = order.get("orderLineItems") or []
        if not line_items:
            items.append({
                "orderId": order_id,
                "orderDate": order_date,
                "itemId": "",
                "title": f"Order {order_id}",
                "qty": str(total_qty),
                "unitPrice": str(round(order_total / total_qty, 2)) if total_qty else "0.00",
                "totalPrice": str(order_total),
                "currency": "USD",
                "status": status,
                "buyerUsername": "",
                "buyerName": "",
                "shippingAddress": "",
                "buyerPhone": "",
                "trackingNumber": "",
                "imagePath": "",
            })
            continue

        for li in line_items:
            if not isinstance(li, dict):
                continue
            listing_summary = li.get("listingSummary") or {}
            item_id = str(listing_summary.get("listingId") or li.get("listingId") or "")
            title_obj = listing_summary.get("title") or li.get("title")
            title = _decode_html_entities(_text_from_spans(title_obj)).strip() or (f"Item {item_id}" if item_id else "Item")
            transaction_id = str(li.get("transactionId") or "")

            qty = 1
            for qkey in ("quantity", "qty", "totalQuantity"):
                if li.get(qkey) is not None:
                    try:
                        qty = int(li.get(qkey))
                        break
                    except (TypeError, ValueError):
                        pass

            unit_price = order_total / total_qty if total_qty else 0.0
            price_obj = li.get("price") or li.get("unitPrice") or li.get("displayPrice")
            if price_obj is not None:
                pt = _text_from_spans(price_obj) if isinstance(price_obj, dict) else str(price_obj)
                pm = re.search(r"[\d,.]+", pt) if pt else None
                if pm:
                    unit_price = float(pm.group(0).replace(",", ""))

            dedup = f"{item_id}|{order_id}|{transaction_id}"
            if dedup in seen:
                continue
            seen.add(dedup)

            items.append({
                "orderId": order_id,
                "orderDate": order_date,
                "itemId": item_id,
                "title": title,
                "qty": str(qty),
                "unitPrice": str(round(unit_price, 2)),
                "totalPrice": str(round(unit_price * qty, 2)),
                "currency": "USD",
                "status": status,
                "buyerUsername": "",
                "buyerName": "",
                "shippingAddress": "",
                "buyerPhone": "",
                "trackingNumber": "",
                "imagePath": "",
            })

    return items


def _extract_sales_from_html(page_html: str) -> List[Dict[str, Any]]:
    """
    Extract seller order data from embedded JSON.
    First tries the seller hub orders.members Grid; then falls back to generic orderId object search.
    """
    items = _extract_sales_from_orders_members(page_html)
    if items:
        LOG.info("Extracted %s sales rows from orders.members.", len(items))
        return items

    items = []
    seen: Set[str] = set()

    for pattern in ['"orderId"', '"_type":"OrderCard"', '"saleId"']:
        pos = 0
        while True:
            idx = page_html.find(pattern, pos)
            if idx < 0:
                break
            start = page_html.rfind("{", max(0, idx - 2), idx + 1)
            if start < 0:
                pos = idx + 1
                continue
            depth = 0
            end = start
            i = start
            while i < min(len(page_html), start + 15000):
                c = page_html[i]
                if c in ('"', "'"):
                    i = _skip_string(page_html, i)
                    continue
                if c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
                    if depth == 0:
                        end = i + 1
                        break
                i += 1
            pos = end
            try:
                obj = json.loads(page_html[start:end])
            except json.JSONDecodeError:
                continue

            order_id = (obj.get("orderId") or obj.get("saleId") or obj.get("orderNumber") or "").strip()
            if not order_id:
                continue

            title = ""
            for key in ("title", "itemTitle", "listingTitle"):
                t = obj.get(key)
                if isinstance(t, str):
                    title = _decode_html_entities(t.strip())
                    break
                if isinstance(t, dict):
                    title = _decode_html_entities(_text_from_spans(t)).strip()
                    if title:
                        break

            item_id = str(obj.get("itemId") or obj.get("listingId") or "")
            qty = str(obj.get("quantity") or obj.get("qty") or 1)
            price_obj = obj.get("price") or obj.get("totalPrice") or obj.get("amount") or {}
            if isinstance(price_obj, dict):
                price_val = price_obj.get("value", price_obj.get("amount", 0))
                currency = price_obj.get("currency", "USD")
            else:
                price_val = float(price_obj) if price_obj else 0
                currency = "USD"

            try:
                total = float(price_val) * int(qty)
            except (TypeError, ValueError):
                total = float(price_val) if price_val else 0

            order_date = _text_from_spans(obj.get("creationDate")) or ""
            for key in ("orderDate", "saleDate", "purchaseDate", "createdDate"):
                d = obj.get(key)
                if d:
                    order_date = order_date or _text_from_spans(d) or str(d).strip()[:50]
                    if order_date:
                        break

            status = _text_from_spans(obj.get("orderStatus")) or (obj.get("status") or "").strip()
            buyer = (obj.get("buyerUsername") or obj.get("buyerId") or obj.get("buyer") or "").strip()
            if isinstance(buyer, dict):
                buyer = buyer.get("username") or buyer.get("userId") or ""

            buyer_name = (obj.get("buyerName") or "").strip()
            addr = obj.get("shippingAddress") or obj.get("shipTo") or {}
            if isinstance(addr, dict):
                parts = [
                    addr.get("fullName") or addr.get("recipientName"),
                    addr.get("addressLine1") or addr.get("street1"),
                    addr.get("city"),
                    addr.get("stateOrProvince") or addr.get("state"),
                    addr.get("postalCode") or addr.get("zip"),
                    addr.get("country") or addr.get("countryCode"),
                ]
                shipping_address = " ".join(str(p).strip() for p in parts if p).strip()
            else:
                shipping_address = str(addr).strip() if addr else ""

            dedup = f"{item_id}|{order_id}"
            if dedup in seen:
                continue
            seen.add(dedup)

            items.append({
                "orderId": order_id,
                "orderDate": order_date,
                "itemId": item_id,
                "title": title or f"Item {item_id}",
                "qty": qty,
                "unitPrice": str(price_val) if price_val else "0.00",
                "totalPrice": str(total),
                "currency": currency,
                "status": status,
                "buyerUsername": buyer,
                "buyerName": buyer_name,
                "shippingAddress": shipping_address,
                "buyerPhone": "",
                "trackingNumber": "",
                "imagePath": "",
            })

    return items


def _js_dom_extract_sales(page: Page) -> List[Dict[str, Any]]:
    """Extract seller orders from the rendered DOM."""
    return page.evaluate(r"""
        () => {
            const results = [];
            const seen = new Set();

            const rows = document.querySelectorAll('table tbody tr, [role="row"]');
            rows.forEach(row => {
                const cells = row.querySelectorAll('td, [role="cell"]');
                if (cells.length < 4) return;

                const getText = (el) => el ? el.textContent.trim() : '';
                const orderId = getText(cells[0]) || getText(cells[1]) || '';
                const orderDate = getText(cells[1]) || getText(cells[2]) || '';
                const titleEl = row.querySelector('a[href*="/itm/"]');
                const title = titleEl ? titleEl.textContent.trim() : '';
                const href = titleEl ? (titleEl.href || '') : '';
                const itemIdMatch = href.match(/\/itm\/(?:[^/]*\/)?(\d+)/);
                const itemId = itemIdMatch ? itemIdMatch[1] : '';

                let price = '0.00';
                const priceEl = row.querySelector('[class*="price"], [class*="amount"]');
                if (priceEl) {
                    const m = priceEl.textContent.match(/[\d,.]+/);
                    if (m) price = m[0].replace(/,/g, '');
                }

                const buyerEl = row.querySelector('[class*="buyer"], [class*="username"]');
                const buyerUsername = buyerEl ? buyerEl.textContent.trim() : '';

                const key = itemId + '|' + orderId;
                if (!orderId && !itemId) return;
                if (seen.has(key)) return;
                seen.add(key);

                results.push({
                    orderId, orderDate, itemId,
                    title: title || ('Item ' + itemId),
                    qty: '1', unitPrice: price, totalPrice: price, currency: 'USD',
                    status: '', buyerUsername, buyerName: '', shippingAddress: '', buyerPhone: '',
                    trackingNumber: '', imagePath: ''
                });
            });

            if (results.length === 0) {
                const cards = document.querySelectorAll('[class*="order-card"], [class*="sale-card"], [data-order-id]');
                cards.forEach(card => {
                    const orderId = card.getAttribute('data-order-id') || card.getAttribute('data-orderid') || '';
                    const link = card.querySelector('a[href*="/itm/"]');
                    const title = link ? link.textContent.trim() : '';
                    const href = link ? (link.href || '') : '';
                    const itemIdMatch = href.match(/\/itm\/(\d+)/);
                    const itemId = itemIdMatch ? itemIdMatch[1] : '';
                    const key = itemId + '|' + orderId;
                    if (seen.has(key)) return;
                    seen.add(key);

                    let price = '0.00';
                    const pEl = card.querySelector('[class*="price"], [class*="amount"]');
                    if (pEl) {
                        const m = pEl.textContent.match(/[\d,.]+/);
                        if (m) price = m[0].replace(/,/g, '');
                    }

                    const buyerEl = card.querySelector('[class*="buyer"]');
                    results.push({
                        orderId, orderDate: '', itemId,
                        title: title || ('Item ' + itemId),
                        qty: '1', unitPrice: price, totalPrice: price, currency: 'USD',
                        status: '', buyerUsername: buyerEl ? buyerEl.textContent.trim() : '',
                        buyerName: '', shippingAddress: '', buyerPhone: '', trackingNumber: '', imagePath: ''
                    });
                });
            }

            return results;
        }
    """)


def _items_to_sales_rows(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Convert raw items to sheet rows with SHEET_HEADERS_SALES keys."""
    rows: List[Dict[str, Any]] = []
    for item in items:
        order_date_raw = (item.get("orderDate") or "").strip()
        order_date = _format_date(order_date_raw) if order_date_raw else order_date_raw
        qty = (item.get("qty") or "1").strip()
        unit_price = (item.get("unitPrice") or "0.00").strip()
        try:
            total = str(round(float(unit_price.replace(",", "")) * int(qty), 2))
        except (ValueError, TypeError):
            total = item.get("totalPrice", "0.00")

        rows.append({
            SHEET_HEADERS_SALES[0]: (item.get("orderId") or "").strip(),
            SHEET_HEADERS_SALES[1]: order_date,
            SHEET_HEADERS_SALES[2]: (item.get("itemId") or "").strip(),
            SHEET_HEADERS_SALES[3]: _decode_html_entities((item.get("title") or "").strip()) or "Item",
            SHEET_HEADERS_SALES[4]: qty,
            SHEET_HEADERS_SALES[5]: normalize_currency(unit_price),
            SHEET_HEADERS_SALES[6]: normalize_currency(total),
            SHEET_HEADERS_SALES[7]: (item.get("currency") or "USD").strip(),
            SHEET_HEADERS_SALES[8]: (item.get("status") or "").strip(),
            SHEET_HEADERS_SALES[9]: (item.get("buyerUsername") or "").strip(),
            SHEET_HEADERS_SALES[10]: (item.get("buyerName") or "").strip(),
            SHEET_HEADERS_SALES[11]: (item.get("shippingAddress") or "").strip(),
            SHEET_HEADERS_SALES[12]: (item.get("buyerPhone") or "").strip(),
            SHEET_HEADERS_SALES[13]: (item.get("trackingNumber") or "").strip(),
            SHEET_HEADERS_SALES[14]: (item.get("imagePath") or "").strip(),
        })
    return rows


def _wait_for_sales_data(page: Page) -> bool:
    try:
        page.wait_for_load_state("networkidle", timeout=20000)
    except Exception:
        try:
            page.wait_for_load_state("domcontentloaded", timeout=15000)
        except Exception:
            pass
    page.wait_for_timeout(4000)

    for _ in range(20):
        if page.locator("table tbody tr, [role='row'], [class*='order'], [class*='sale']").count() > 0:
            LOG.info("Sales order content detected.")
            return True
        if "orderId" in page.content() or "saleId" in page.content():
            LOG.info("Sales JSON/data detected.")
            return True
        page.wait_for_timeout(1000)
    return True


def _go_to_next_sales_page(page: Page, current_page: int) -> bool:
    next_btn = page.locator("button[aria-label='Next page'], button.pagination__next, a[aria-label='Next']")
    if next_btn.count() > 0:
        try:
            btn = next_btn.first
            if btn.is_visible() and btn.get_attribute("aria-disabled") != "true":
                btn.click()
                page.wait_for_timeout(3000)
                return True
        except Exception as e:
            LOG.debug("Next page click failed: %s", e)

    numbered = page.locator(f"button.pagination__item:has-text('{current_page + 1}')")
    if numbered.count() > 0 and numbered.first.is_visible():
        try:
            numbered.first.click()
            page.wait_for_timeout(3000)
            return True
        except Exception:
            pass
    return False


def fetch_sales(
    username: Optional[str] = None,
    password: Optional[str] = None,
    headless: bool = False,
    progress_callback: ProgressCallback = None,
    page_callback: PageCallback = None,
) -> List[Dict[str, Any]]:
    """
    Scrape eBay seller orders (My eBay > Selling > Orders) and return rows for Google Sheets.
    Uses SHEET_HEADERS_SALES columns.
    """
    pc = progress_callback

    if pc:
        pc("Launching browser for sales...")
    with sync_playwright() as pw:
        context = get_logged_in_context(pw, username=username, password=password, headless=headless)
        page = context.pages[0] if context.pages else context.new_page()

        if pc:
            pc("Navigating to seller orders...")
        LOG.info("Navigating to %s", SELLER_ORDERS_URL)
        page.goto(SELLER_ORDERS_URL, wait_until="domcontentloaded", timeout=config.REQUEST_TIMEOUT)

        if pc:
            pc("Waiting for sales data...")
        _wait_for_sales_data(page)

        all_rows: List[Dict[str, Any]] = []
        global_seen: Set[str] = set()
        page_num = 1
        max_pages = 50

        while page_num <= max_pages:
            if pc:
                pc(f"Scraping sales page {page_num}...")
            LOG.info("=== Scraping seller orders page %s ===", page_num)

            _save_debug_html(page, f"page{page_num}")

            page_html = ""
            for attempt in range(3):
                try:
                    page_html = page.content()
                    break
                except Exception as e:
                    LOG.warning("page.content() failed (attempt %s): %s", attempt + 1, e)
                    page.wait_for_timeout(2000)

            raw_items = _extract_sales_from_html(page_html) if page_html else []

            new_items = []
            for item in raw_items:
                key = f"{item.get('itemId')}|{item.get('orderId')}"
                if key not in global_seen:
                    global_seen.add(key)
                    new_items.append(item)

            if not new_items:
                raw_items = _js_dom_extract_sales(page)
                for item in raw_items:
                    key = f"{item.get('itemId')}|{item.get('orderId')}"
                    if key not in global_seen:
                        global_seen.add(key)
                        new_items.append(item)

            rows = _items_to_sales_rows(new_items)

            if rows:
                all_rows.extend(rows)
                if pc:
                    pc(f"Page {page_num}: {len(rows)} sales.")
                if page_callback:
                    page_callback(page_num, rows)
            else:
                if page_num > 1:
                    break

            if not _go_to_next_sales_page(page, page_num):
                break
            page_num += 1

        # Buyer detail pass: for each unique order, open order detail page and fill buyer name, address, phone, tracking, image
        unique_order_ids = list({(r.get(SHEET_HEADERS_SALES[0]) or "").strip() for r in all_rows if (r.get(SHEET_HEADERS_SALES[0]) or "").strip()})
        if unique_order_ids and (pc or True):
            if pc:
                pc(f"Fetching buyer details for {len(unique_order_ids)} orders...")
            for i, order_id in enumerate(unique_order_ids):
                if pc:
                    pc(f"Buyer details {i + 1}/{len(unique_order_ids)}...")
                details = _fetch_buyer_details_from_order_detail(page, order_id)
                image_path = ""
                if details.get("imageUrl"):
                    image_path = _download_image_to_local(details["imageUrl"], order_id.replace("-", "_"))
                for row in all_rows:
                    if (row.get(SHEET_HEADERS_SALES[0]) or "").strip() != order_id:
                        continue
                    if details.get("buyerName"):
                        row[SHEET_HEADERS_SALES[10]] = details["buyerName"]
                    if details.get("shippingAddress"):
                        row[SHEET_HEADERS_SALES[11]] = details["shippingAddress"]
                    if details.get("buyerPhone"):
                        row[SHEET_HEADERS_SALES[12]] = details["buyerPhone"]
                    if details.get("trackingNumber"):
                        row[SHEET_HEADERS_SALES[13]] = details["trackingNumber"]
                    if image_path:
                        row[SHEET_HEADERS_SALES[14]] = image_path

        context.close()

    if pc:
        pc(f"Sales sync done. Total: {len(all_rows)}.")
    LOG.info("Total sales rows: %s", len(all_rows))
    return all_rows
