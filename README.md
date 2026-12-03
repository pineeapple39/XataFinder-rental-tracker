# XataFinder

A self-hosted rental-listing tracker for the Irish market. It watches **Daft.ie** and **MyHome.ie** searches, filters new listings by price per bedroom, and sends matches to subscribers through a **Telegram bot**, usually within minutes of a listing going live.

I built it while looking for a place to live in Dublin, where good listings are gone within hours. It found my current home, and it still runs for a friend.

> Personal, non-commercial project. Built with AI assistance (Claude, Cursor). I designed the architecture, assembled the pieces, and deployed and debugged it myself.

## How it works

```
 Telegram user ──/start, paste search URL──▶  bot.py  (container: telegram_bot)
                                               │  stores subscribers + target URLs
                                               ▼
                                        SQLite  data/seen.db  (shared volume, WAL mode)
                                               ▲
 schedule (cron) ──▶  python -m scrapers  (container: daft_scraper)
                        ├─ daft_scraper.py    headless Chrome → parse listings
                        └─ myhome_scraper.py  headless Chrome → parse listings
                               │
                               ├─ skip listings already in seen_listings
                               ├─ filter: price ÷ bedrooms ≤ €901/month
                               └─ broadcast alert via Telegram Bot API to all subscribers
```

- **Bot** (`bot.py`): anyone who sends `/start` is subscribed. Pasting a Daft or MyHome search URL updates the search the scrapers follow. Daft URLs are forced to newest-first.
- **Scrapers** (`scrapers/`): each run checks Daft, then MyHome. They load the search page in headless Chrome (SeleniumBase on a virtual display), extract the listings, and normalise price and bedroom counts, including weekly prices and studios.
- **Deduplication**: every listing ID is stored in SQLite, so each listing is announced only once.
- **Alerts**: each alert is an HTML-formatted Telegram message with the price, bedrooms, €/bedroom ratio and a link.

## Tech stack

Python 3.11 · SeleniumBase · curl_cffi · pyTelegramBotAPI · SQLite · Docker / Docker Compose · Linux VM on Oracle Cloud (OCI)

## Run it

1. Create a bot with [@BotFather](https://t.me/BotFather) and copy its token.
2. Create a `.env` file (never commit it):
   ```env
   TELEGRAM_BOT_TOKEN=123456:your-token
   # optional outbound proxy, format IP:port:login:password
   PROXY=
   ```
3. Start the bot:
   ```bash
   docker compose up -d --build telegram_bot
   ```
4. Run the scrapers on a schedule, for example every 10 minutes with cron:
   ```bash
   */10 * * * * cd /path/to/XataFinder && docker compose run --rm daft_scraper python -m scrapers
   ```
5. Send `/start` to your bot, then paste a Daft.ie or MyHome.ie search URL.

`tools/stat` reads the scraper logs and prints a summary of matched, filtered and skipped listings since its last run.

## What I learned

- **Containers**: the prebuilt Selenium image I depended on disappeared from Docker Hub, so I rewrote the Dockerfile to install Chrome and a matching chromedriver myself.
- **Linux & networking on a cloud VM**: I locked myself out of my Oracle Cloud instance with a bad firewall rule and had to rebuild it. Now I'm much more careful when I change firewall rules.
- **Keeping request volume low**: sites rate-limit datacenter IP addresses, so the scraper runs one search at a time on a slow schedule rather than one search per user.
- **Secrets hygiene**: tokens and credentials live in `.env`, outside version control.

## Limitations / next steps

- One shared search at a time. Per-user searches would multiply request volume.
- The €/bedroom threshold is hard-coded and should be configurable from the bot.
- No automated tests yet.
