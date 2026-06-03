import json
import sqlite3
import time
import random
import logging
import re
from pathlib import Path
from curl_cffi import requests as cf_requests
from seleniumbase import SB

from config import BOT_TOKEN, CHAT_ID

BASE_DIR = Path(__file__).resolve().parent

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)s  %(message)s",
    handlers=[
        logging.FileHandler(BASE_DIR / "scraper.log"),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger(__name__)

# Default URL fallback if database setting is empty
DEFAULT_FALLBACK_URL = "https://www.daft.ie/property-for-rent/dublin?sort=publishDateDesc&rentalPriceMax=3000"

def db_connect() -> sqlite3.Connection:
    conn = sqlite3.connect(BASE_DIR / "seen.db", timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS seen_listings (
            id       TEXT PRIMARY KEY,
            seen_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    return conn

def get_target_url(conn: sqlite3.Connection) -> str:
    try:
        res = conn.execute("SELECT value FROM bot_settings WHERE key = 'target_url'").fetchone()
        return res[0] if res else DEFAULT_FALLBACK_URL
    except sqlite3.OperationalError:
        return DEFAULT_FALLBACK_URL

def already_seen(conn: sqlite3.Connection, lid: str) -> bool:
    return conn.execute("SELECT 1 FROM seen_listings WHERE id = ?", (lid,)).fetchone() is not None

def mark_seen_many(conn: sqlite3.Connection, lid_list: list[str]) -> None:
    if not lid_list:
        return
    conn.executemany("INSERT OR IGNORE INTO seen_listings (id) VALUES (?)", ((lid,) for lid in lid_list))
    conn.commit()

def fetch_listings_from_dom(sb: SB, url: str) -> list:
    log.info(f"Opening browser window for target target viewport: {url}")
    try:
        sb.uc_open_with_reconnect(url, reconnect_time=4)
        sb.wait_for_element_present("script#__NEXT_DATA__", timeout=15)
    except Exception as exc:
        log.error(f"Navigation or Cloudflare clearance failed: {exc}")
        return []

    try:
        raw_json = sb.execute_script('return document.getElementById("__NEXT_DATA__").textContent;')
        data = json.loads(raw_json)
        page_props = data.get("props", {}).get("pageProps", {})
        listings = page_props.get("listings", [])
        if not listings:
            listings = page_props.get("searchResult", {}).get("listings", [])
        return listings
    except Exception as e:
        log.error(f"Failed to read raw state engine from DOM: {e}")
        return []

def expand_item(item: dict) -> list[dict]:
    listing = item.get("listing", item)
    if listing.get("propertyType") != "Private Rental Sector":
        return [listing]
    
    subunits = listing.get("prs", {}).get("subUnits", [])
    if not subunits:
        return []
    
    expanded = []
    for unit in subunits:
        synthetic = {
            "id":              unit.get("id"),
            "daftShortcode":   unit.get("daftShortcode"),
            "title":           listing.get("title"),
            "price":           unit.get("price", ""),
            "seoFriendlyPath": listing.get("seoFriendlyPath"),
            "seller":          listing.get("seller", {}),
            "_is_prs_unit":    True,
        }
        expanded.append(synthetic)
    return expanded

def parse_price(price_str: str) -> int:
    """Extracts the integer value from a string like '€2,500 per month'."""
    if not price_str:
        return 999999  # Safely reject if no price is listed
        
    digits = re.sub(r'[^\d]', '', price_str)
    if not digits:
        return 999999
        
    val = int(digits)
    
    # Catch edge cases where rent is listed weekly
    if "week" in price_str.lower() or "pw" in price_str.lower():
        val = val * 4
        
    return val

def send_alert(listing: dict) -> bool:
    path   = listing.get("seoFriendlyPath", "")
    url    = f"https://www.daft.ie{path}"
    price  = listing.get("price") or listing.get("abbreviatedPrice") or "Price Hidden"
    title  = listing.get("title", "Unknown Location")
    agent  = listing.get("seller", {}).get("name", "Individual/Unspecified")
    is_prs = "  ⚠️ <i>(PRS Multi-Unit Build)</i>" if listing.get("_is_prs_unit") else ""

    text = (
        f"🔥 <b>NEW LISTING DETECTED!</b>{is_prs}\n\n"
        f"🏠 <b>{title}</b>\n"
        f"💶 {price}\n"
        f"🏢 Agency: {agent}\n\n"
        f"⚡️ <a href='{url}'>Open Listing on Daft →</a>"
    )
    
    telegram_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    try:
        r = cf_requests.post(
            telegram_url,
            data={"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML"},
            timeout=10,
        )
        return r.status_code == 200
    except Exception:
        return False

def run() -> None:
    log.info("── scan interval sync started ──")
    conn = db_connect()
    target_url = get_target_url(conn)
    
    with SB(uc=True, headless=True, xvfb=True) as sb:
        items = fetch_listings_from_dom(sb, target_url)
        
    sent = skipped = filtered = 0
    new_ids = []

    for item in items:
        listings = expand_item(item)
        for listing in listings:
            lid = str(listing.get("id") or listing.get("daftShortcode", "") or "")
            if not lid: 
                continue
            
            if already_seen(conn, lid):
                skipped += 1
                continue
                
            # --- HARD PRICE GUARDRAIL ---
            raw_price = listing.get("price") or listing.get("abbreviatedPrice") or ""
            parsed_value = parse_price(raw_price)
            
            if parsed_value > 3000:
                log.debug(f"Filtered out luxury ad [{lid}]: {raw_price}")
                filtered += 1
                new_ids.append(lid) # Mark it as seen so we don't check it again
                continue
            
            # ----------------------------
            
            # If it passes the filter and is new, alert!
            if send_alert(listing):
                log.info(f"Notification triggered for brand new listing: {lid} ({raw_price})")
                sent += 1
                new_ids.append(lid)
                time.sleep(2)

    # Batch save all found IDs
    if items:
        for item in items:
            for sub in expand_item(item):
                if sub.get("id"):
                    new_ids.append(str(sub["id"]))
        mark_seen_many(conn, list(set(new_ids)))

    log.info(f"── cycle ended: {sent} notified, {filtered} filtered out, {skipped} skipped unchanged ──")
    conn.close()

if __name__ == "__main__":
    run()
