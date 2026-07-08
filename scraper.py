import json
import os
import sqlite3
import time
import random
import logging
import re
from pathlib import Path
from curl_cffi import requests as cf_requests
from seleniumbase import SB

from config import BOT_TOKEN  # CHAT_ID is no longer strictly required here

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

DEFAULT_FALLBACK_URL = "https://www.daft.ie/property-for-rent/dublin?sort=publishDateDesc&rentalPriceMax=6000"

def get_selenium_proxy() -> str | None:
    """Parse PROXY=IP:port:login:password into SeleniumBase format login:password@IP:port."""
    raw = os.getenv("PROXY", "").strip()
    if not raw:
        return None
    parts = raw.split(":")
    if len(parts) < 4:
        log.warning("PROXY env invalid (expected IP:port:login:password), ignoring")
        return None
    ip, port, login = parts[0], parts[1], parts[2]
    password = ":".join(parts[3:])
    return f"{login}:{password}@{ip}:{port}"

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

def get_subscribers(conn: sqlite3.Connection) -> list[int]:
    """Retrieves all registered user chat IDs from the database."""
    rows = conn.execute("SELECT chat_id FROM subscribers").fetchall()
    return [row[0] for row in rows]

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

def fetch_listings_from_dom(sb: SB, url: str, *, use_proxy: bool = False) -> list:
    log.info(f"Opening_browser_window_for_target_target_viewport: {url}")
    try:
        if use_proxy:
            sb.activate_cdp_mode(url)
        else:
            sb.uc_open_with_reconnect(url, reconnect_time=8)
        sb.wait_for_element_present("script#__NEXT_DATA__", timeout=15)
    except Exception as exc:
        log.error(f"Navigation_or_Cloudflare_clearance_failed: {exc}")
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
        log.error(f"Failed_to_read_raw_state_engine_from_DOM: {e}")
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
            "beds":            unit.get("beds") or unit.get("numBedrooms") or listing.get("beds") or listing.get("numBedrooms"),
            "seoFriendlyPath": listing.get("seoFriendlyPath"),
            "seller":          listing.get("seller", {}),
            "_is_prs_unit":    True,
        }
        expanded.append(synthetic)
    return expanded

def parse_price(price_str: str) -> int:
    if not price_str:
        return 999999
    digits = re.sub(r'[^\d]', '', price_str)
    if not digits:
        return 999999
    val = int(digits)
    if "week" in price_str.lower() or "pw" in price_str.lower():
        val = int(val * 4.33)
    return val

def parse_beds(beds_val) -> int:
    if isinstance(beds_val, int):
        return max(1, beds_val)
    if not beds_val:
        return 1
    beds_str = str(beds_val).lower()
    if "studio" in beds_str:
        return 1
    digits = re.sub(r'[^\d]', '', beds_str)
    if not digits:
        return 1
    return max(1, int(digits))

def broadcast_alert(listing: dict, beds: int, ratio: int, chat_ids: list[int]) -> bool:
    """Sends the alert to all registered users."""
    path   = listing.get("seoFriendlyPath", "")
    url    = f"https://www.daft.ie{path}"
    price  = listing.get("price") or listing.get("abbreviatedPrice") or "Price Hidden"
    title  = listing.get("title", "Unknown Location")
    agent  = listing.get("seller", {}).get("name", "Individual/Unspecified")
    is_prs = "  ⚠️ <i>(PRS Multi-Unit Build)</i>" if listing.get("_is_prs_unit") else ""

    text = (
        f"🔥 <b>VALUE DEAL DETECTED!</b>{is_prs}\n\n"
        f"🏠 <b>{title}</b>\n"
        f"🛏️ {beds} Bed(s)  |  💶 {price}\n"
        f"📊 <b>Ratio: €{ratio} / bedroom / month</b>\n"
        f"🏢 Agency: {agent}\n\n"
        f"⚡️ <a href='{url}'>Open Listing on Daft →</a>"
    )
    
    telegram_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    
    success = False
    for cid in chat_ids:
        try:
            r = cf_requests.post(
                telegram_url,
                data={"chat_id": cid, "text": text, "parse_mode": "HTML"},
                timeout=10,
            )
            if r.status_code == 200:
                success = True
            # Small sleep to protect against global Telegram rate-limiting thresholds
            time.sleep(0.2)
        except Exception as e:
            log.error(f"Failed delivery to user {cid}: {e}")
            
    return success

def run() -> None:
    log.info("── broadcast_scan_cycle_started ──")
    conn = db_connect()
    target_url = get_target_url(conn)
    subscribers = get_subscribers(conn)
    
    if not subscribers:
        log.info("No active subscribers in database. Skipping network scan.")
        conn.close()
        return

    proxy = get_selenium_proxy()
    sb_kwargs = {"uc": True, "headless": True, "xvfb": True}
    if proxy:
        sb_kwargs["proxy"] = proxy
        log.info(f"Using proxy {proxy.rsplit('@', 1)[-1]}")

    with SB(**sb_kwargs) as sb:
#    with SB(uc=True, headless=False) as sb:
        items = fetch_listings_from_dom(sb, target_url, use_proxy=bool(proxy))
        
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
                
            raw_price = listing.get("price") or listing.get("abbreviatedPrice") or ""
            parsed_price = parse_price(raw_price)
            
            raw_beds = listing.get("beds") or listing.get("numBedrooms") or ""
            parsed_beds = parse_beds(raw_beds)
            
            ratio = int(parsed_price / parsed_beds)
            
            if ratio > 901:
                filtered += 1
                new_ids.append(lid)
                continue
            
            if broadcast_alert(listing, parsed_beds, ratio, subscribers):
                log.info(f"Broadcast completed for entry: {lid}")
                sent += 1
                new_ids.append(lid)

    if items:
        for item in items:
            for sub in expand_item(item):
                if sub.get("id"):
                    new_ids.append(str(sub["id"]))
        mark_seen_many(conn, list(set(new_ids)))

    log.info(f"── cycle ended: {sent} broadcasted, {filtered} filtered, {skipped} skipped ──")
    conn.close()

if __name__ == "__main__":
    run() 
