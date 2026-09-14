import json
import sqlite3

from seleniumbase import SB

from config import LOG_DIR
from scrapers.common import (
    already_seen,
    db_connect,
    get_scraper_logger,
    get_selenium_proxy,
    get_subscribers,
    mark_seen_many,
    parse_beds,
    parse_price,
    send_telegram,
)

log = get_scraper_logger("daft", "daft_scraper.log")

DEFAULT_FALLBACK_URL = "https://www.daft.ie/property-for-rent/dublin?sort=publishDateDesc&rentalPriceMax=6000"


def get_target_url(conn: sqlite3.Connection) -> str:
    try:
        res = conn.execute("SELECT value FROM bot_settings WHERE key = 'target_url'").fetchone()
        return res[0] if res else DEFAULT_FALLBACK_URL
    except sqlite3.OperationalError:
        return DEFAULT_FALLBACK_URL

def fetch_listings_from_dom(sb: SB, url: str, *, use_proxy: bool = False) -> list:
    log.info("Opening browser for Daft target: %s", url)
    try:
        if use_proxy:
            sb.activate_cdp_mode(url)
        else:
            sb.uc_open_with_reconnect(url, reconnect_time=8)

        sb.sleep(6)
        for attempt in range(1, 4):
            log.info("Turnstile click attempt %d/3", attempt)
            try:
                sb.uc_gui_click_captcha()
            except Exception as click_exc:
                log.warning("uc_gui_click_captcha raised (may be harmless): %s", click_exc)
            sb.sleep(4)
            if sb.is_element_present("script#__NEXT_DATA__"):
                break

        try:
            sb.save_screenshot(str((LOG_DIR / "last_turnstile.png").resolve()))
            log.info("Post-turnstile screenshot saved to logs/last_turnstile.png")
        except Exception as ss_exc:
            log.warning("Failed to save turnstile screenshot: %s", ss_exc)

        sb.wait_for_element_present("script#__NEXT_DATA__", timeout=15)
    except Exception as exc:
        log.error("Navigation or Cloudflare clearance failed: %s", exc)
        try:
            sb.save_screenshot(str((LOG_DIR / "last_failure.png").resolve()))
            log.info("Failure screenshot saved to logs/last_failure.png")
        except Exception:
            pass
        return []

    try:
        raw_json = sb.execute_script('return document.getElementById("__NEXT_DATA__").textContent;')
        data = json.loads(raw_json)
        page_props = data.get("props", {}).get("pageProps", {})
        listings = page_props.get("listings", [])
        if not listings:
            listings = page_props.get("searchResult", {}).get("listings", [])
        return listings
    except Exception as exc:
        log.error("Failed to read __NEXT_DATA__ from DOM: %s", exc)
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


def broadcast_alert(listing: dict, beds: int, ratio: int, chat_ids: list[int]) -> bool:
    path = listing.get("seoFriendlyPath", "")
    url = f"https://www.daft.ie{path}"
    price = listing.get("price") or listing.get("abbreviatedPrice") or "Price Hidden"
    title = listing.get("title", "Unknown Location")
    agent = listing.get("seller", {}).get("name", "Individual/Unspecified")
    is_prs = "  ⚠️ <i>(PRS Multi-Unit Build)</i>" if listing.get("_is_prs_unit") else ""

    text = (
        f"🔥 <b>VALUE DEAL DETECTED!</b>{is_prs}\n\n"
        f"🏠 <b>{title}</b>\n"
        f"🛏️ {beds} Bed(s)  |  💶 {price}\n"
        f"📊 <b>Ratio: €{ratio} / bedroom / month</b>\n"
        f"🏢 Agency: {agent}\n\n"
        f"⚡️ <a href='{url}'>Open Listing on Daft →</a>"
    )
    return send_telegram(text, chat_ids, log)


def run() -> None:
    log.info("── daft scan cycle started ──")
    conn = None
    try:
        conn = db_connect()
        target_url = get_target_url(conn)
        subscribers = get_subscribers(conn)

        if not subscribers:
            log.info("No active subscribers in database. Skipping network scan.")
            return

        proxy = get_selenium_proxy(log)
        sb_kwargs = {"uc": True, "xvfb": True}
        if proxy:
            sb_kwargs["proxy"] = proxy
            log.info("Using proxy %s", proxy.rsplit("@", 1)[-1])

        try:
            with SB(**sb_kwargs) as sb:
                items = fetch_listings_from_dom(sb, target_url, use_proxy=bool(proxy))
        except Exception as exc:
            log.error("Selenium session failed: %s", exc)
            return

        sent = skipped = filtered = 0
        new_ids: list[str] = []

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
                parsed_beds = parse_beds(listing.get("beds") or listing.get("numBedrooms") or "")
                ratio = int(parsed_price / parsed_beds)

                if ratio > 901:
                    filtered += 1
                    new_ids.append(lid)
                    continue

                if broadcast_alert(listing, parsed_beds, ratio, subscribers):
                    log.info("Broadcast completed for entry: %s", lid)
                    sent += 1
                    new_ids.append(lid)

        if items:
            for item in items:
                for sub in expand_item(item):
                    if sub.get("id"):
                        new_ids.append(str(sub["id"]))
            mark_seen_many(conn, list(set(new_ids)))

        log.info(
            "── cycle ended: %d broadcasted, %d filtered, %d skipped ──",
            sent,
            filtered,
            skipped,
        )
    except sqlite3.Error as exc:
        log.error("Database error: %s", exc)
    except Exception as exc:
        log.error("Unexpected error in scan cycle: %s", exc)
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    run()
