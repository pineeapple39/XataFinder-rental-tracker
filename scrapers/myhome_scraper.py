import json
import sqlite3

from seleniumbase import SB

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

log = get_scraper_logger("myhome", "myhome_scraper.log")

DEFAULT_FALLBACK_URL = "https://www.myhome.ie/rentals/dublin/property-to-rent"
MYHOME_ID_PREFIX = "myhome:"


def get_target_url(conn: sqlite3.Connection) -> str:
    try:
        res = conn.execute(
            "SELECT value FROM bot_settings WHERE key = 'myhome_target_url'"
        ).fetchone()
        return res[0] if res else DEFAULT_FALLBACK_URL
    except sqlite3.OperationalError:
        return DEFAULT_FALLBACK_URL


def listing_id(raw: dict) -> str:
    pid = raw.get("PropertyId") or raw.get("id")
    return f"{MYHOME_ID_PREFIX}{pid}" if pid else ""


def build_description(raw: dict) -> str:
    snippet = (raw.get("CustomData") or {}).get("PromotionalSnippet", "").strip()
    if snippet:
        return snippet
    parts = [
        raw.get("PropertyType"),
        raw.get("BedsString"),
        raw.get("BathString"),
        f"BER {raw['BerRating']}" if raw.get("BerRating") else None,
    ]
    return " · ".join(p for p in parts if p)


def normalize_listing(raw: dict) -> dict:
    seo_url = raw.get("SeoUrl") or raw.get("BrochureUrl") or ""
    return {
        "id": listing_id(raw),
        "propertyId": raw.get("PropertyId") or raw.get("id"),
        "title": raw.get("DisplayAddress") or raw.get("Address") or "Unknown Location",
        "address": raw.get("DisplayAddress") or raw.get("Address") or "",
        "price": raw.get("PriceAsString") or "",
        "beds": raw.get("NumberOfBeds") or raw.get("BedsString") or "",
        "baths": raw.get("NumberOfBathrooms") or raw.get("BathString") or "",
        "description": build_description(raw),
        "propertyType": raw.get("PropertyType") or "",
        "berRating": raw.get("BerRating") or "",
        "seoUrl": seo_url,
        "url": f"https://www.myhome.ie{seo_url}" if seo_url else "",
        "agent": raw.get("GroupName") or "Individual/Unspecified",
        "isBuildToRent": bool(raw.get("IsBuildToRent") or raw.get("IsBuildToRentDevelopment")),
    }


def extract_search_results(ng_state: dict) -> list[dict]:
    resolver_key = next((k for k in ng_state if k.startswith("SEARCH_RESOLVER:")), None)
    if not resolver_key:
        log.warning("No SEARCH_RESOLVER entry found in ng-state payload")
        return []

    payload = ng_state.get(resolver_key) or {}
    results = payload.get("SearchResults") or []
    if not results:
        log.warning("SearchResults empty in ng-state (key=%s)", resolver_key)
    return [normalize_listing(item) for item in results]


def fetch_listings_from_dom(sb: SB, url: str, *, use_proxy: bool = False) -> list[dict]:
    log.info("Opening browser for MyHome target: %s", url)
    try:
        if use_proxy:
            sb.activate_cdp_mode(url)
        else:
            sb.uc_open_with_reconnect(url, reconnect_time=8)
        sb.wait_for_element_present("script#ng-state", timeout=20)
    except Exception as exc:
        log.error("Navigation or page load failed: %s", exc)
        return []

    try:
        raw_json = sb.execute_script(
            'return document.getElementById("ng-state").textContent;'
        )
        if not raw_json:
            log.error("ng-state script tag present but empty")
            return []
        ng_state = json.loads(raw_json)
        listings = extract_search_results(ng_state)
        log.info("Parsed %d listings from ng-state", len(listings))
        return listings
    except json.JSONDecodeError as exc:
        log.error("Failed to decode ng-state JSON: %s", exc)
        return []
    except Exception as exc:
        log.error("Failed to read listings from DOM: %s", exc)
        return []


def broadcast_alert(listing: dict, beds: int, ratio: int, chat_ids: list[int]) -> bool:
    url = listing.get("url") or "https://www.myhome.ie"
    price = listing.get("price") or "Price Hidden"
    title = listing.get("title", "Unknown Location")
    agent = listing.get("agent", "Individual/Unspecified")
    btr = "  ⚠️ <i>(Build To Rent)</i>" if listing.get("isBuildToRent") else ""
    description = listing.get("description", "")

    text = (
        f"🔥 <b>MYHOME VALUE DEAL!</b>{btr}\n\n"
        f"🏠 <b>{title}</b>\n"
        f"🛏️ {beds} Bed(s)  |  💶 {price}\n"
        f"📊 <b>Ratio: €{ratio} / bedroom / month</b>\n"
        f"🏢 Agency: {agent}\n"
    )
    if description:
        text += f"📝 {description}\n"
    text += f"\n⚡️ <a href='{url}'>Open Listing on MyHome →</a>"
    return send_telegram(text, chat_ids, log)


def run() -> None:
    log.info("── myhome scan cycle started ──")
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

        for listing in items:
            lid = listing.get("id") or ""
            if not lid:
                continue

            if already_seen(conn, lid):
                skipped += 1
                continue

            raw_price = listing.get("price") or ""
            parsed_price = parse_price(raw_price)
            parsed_beds = parse_beds(listing.get("beds"))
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
            for listing in items:
                if listing.get("id"):
                    new_ids.append(listing["id"])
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
