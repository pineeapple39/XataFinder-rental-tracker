You are migrating a Daft.ie property alert scraper from a SeleniumBase DOM 
extraction architecture to a Hybrid architecture. The hybrid approach splits 
Cloudflare bypass from data collection: a Playwright browser runs periodically 
to harvest a real cf_clearance cookie, which is then stored and reused by 
curl_cffi to hit Daft's internal API directly on every scrape cycle.

## Important constraints before you start

- Docker configuration (docker-compose.yml, Dockerfile) lives on a separate 
  server branch. Do not create, modify, or reference any Docker files in this 
  branch. All changes are Python-only.
- Do not modify bot.py or the seen.db schema.
- Do not rename any existing files unless fully replacing them.

## Current codebase — read all files before touching anything

- bot.py             — Telegram bot, telebot library, multi-subscriber, SQLite
- scraper.py         — current scraper, SeleniumBase DOM via __NEXT_DATA__
- config.py          — API_URL, filter constants, BOT_TOKEN, parse helpers
- refresh_cookies.py — existing Playwright script that extracts cf_clearance 
                       and writes to .env. This is the starting point for 
                       the token harvester.
- .env               — environment variables including TELEGRAM_BOT_TOKEN
- seen.db            — SQLite with seen_listings, subscribers, bot_settings

## Target architecture

### 1. token_harvester.py

Extract and expand refresh_cookies.py into a standalone production-grade 
module. It must:

- Import playwright-stealth and apply it to every new page before navigation
- Launch Playwright Chromium with headless=True by default. Read a HEADLESS 
  env var so it can be toggled to False for local debugging without code changes
- Navigate to https://www.daft.ie/property-for-rent/dublin
- Wait for cf_clearance cookie to appear (poll every 500ms, timeout 30s)
- Capture: cf_clearance value, all cookies as a JSON string, and the 
  User-Agent string the browser used
- Store results in seen.db in a new table:

    CREATE TABLE IF NOT EXISTS cf_tokens (
        id            INTEGER PRIMARY KEY,
        cf_clearance  TEXT,
        cookies_json  TEXT,
        user_agent    TEXT,
        harvested_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )

- Only ever keep the latest row — delete older rows after inserting a new one
- Expose a synchronous harvest_token() function. Playwright is async internally 
  but the wrapper must use asyncio.run() so scraper.py can call it without 
  any async/await. Handle the edge case where an event loop is already running 
  by using loop.run_until_complete() as a fallback.
- When run directly as a script, call harvest_token() once and print 
  confirmation with the first 40 characters of the cf_clearance value.

### 2. scraper.py — full rewrite

Replace fetch_listings_from_dom() and the SeleniumBase import with a new 
fetch_listings_from_api() function using curl_cffi. Everything else in 
scraper.py stays identical.

Target endpoint:
  POST https://gateway.daft.ie/api/v2/ads/listings
  ?mediaSizes=size720x480&mediaSizes=size72x52

Load the latest row from cf_tokens to build the request. Use the stored 
user_agent for the User-Agent header and pass all cookies from cookies_json.

Required headers:
  authority:      gateway.daft.ie
  accept:         application/json
  content-type:   application/json
  x-daft-source:  WEB
  brand:          daft
  origin:         https://www.daft.ie
  referer:        https://www.daft.ie/

Request body:
{
  "section": "residential-to-rent",
  "filters": [
    { "name": "adState", "values": ["published"] }
  ],
  "geoFilter": {
    "storedShapeIds": ["1527"],
    "geoSearchType": "STORED_SHAPE"
  },
  "ranges": [
    { "name": "rentalPrice", "from": 0, "to": 6000 }
  ],
  "sort": "publishDateDesc",
  "paging": { "from": 0, "size": 20 },
  "sections": ["residential-to-rent"]
}

Token refresh logic — this is critical:
- If the API returns a 403, or if the response Content-Type is not 
  application/json, or if the response body contains "cf-ray" as a string, 
  treat it as a Cloudflare block
- On a block: call harvest_token() to refresh, then rebuild the request 
  with the new token and retry exactly once
- If the retry also fails, log the error at ERROR level and return an empty 
  list — do not crash the process
- Log every HTTP status code at INFO level so failures are visible in 
  scraper.log

Keep the following functions completely unchanged:
  db_connect(), get_subscribers(), get_target_url(), already_seen(), 
  mark_seen_many(), expand_item(), parse_price(), parse_beds(), 
  broadcast_alert(), and the ratio filter threshold of 901.

Fix the dedup bug in run() while you are there: new_ids is currently 
appended to twice — once inside the main loop and once in a second block 
that re-iterates all items after the loop. Remove the second block entirely. 
IDs should be collected once inside the main loop and committed once at the 
end via mark_seen_many().

### 3. requirements.txt

Update to reflect the new stack:
- Remove seleniumbase
- Keep curl_cffi
- Add playwright
- Add playwright-stealth
- Keep telebot, python-dotenv, and all other existing dependencies

## Deliverables in order

1. Create token_harvester.py
2. Rewrite scraper.py  
3. Update requirements.txt
4. Print a short summary of every change made and why

Do not touch bot.py, config.py, .env, seen.db, or any Docker files.
