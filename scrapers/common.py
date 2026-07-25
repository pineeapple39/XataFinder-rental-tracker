import logging
import os
import re
import sqlite3
import time

from curl_cffi import requests as cf_requests

from config import BOT_TOKEN, DB_PATH, LOG_DIR

LOG_FORMAT = "%(asctime)s  %(levelname)s  %(message)s"


def setup_root_logging() -> None:
    root = logging.getLogger()
    if root.handlers:
        return
    logging.basicConfig(
        level=logging.INFO,
        format=LOG_FORMAT,
        handlers=[logging.StreamHandler()],
    )


def get_scraper_logger(name: str, log_filename: str) -> logging.Logger:
    """Named logger with its own file handler; propagates to root when configured."""
    setup_root_logging()
    logger = logging.getLogger(name)
    log_path = str((LOG_DIR / log_filename).resolve())

    for handler in logger.handlers:
        if isinstance(handler, logging.FileHandler) and handler.baseFilename == log_path:
            return logger

    file_handler = logging.FileHandler(log_path)
    file_handler.setFormatter(logging.Formatter(LOG_FORMAT))
    logger.addHandler(file_handler)
    logger.setLevel(logging.INFO)
    logger.propagate = True
    return logger


def get_selenium_proxy(log: logging.Logger) -> str | None:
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
    conn = sqlite3.connect(DB_PATH, timeout=30)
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
    rows = conn.execute("SELECT chat_id FROM subscribers").fetchall()
    return [row[0] for row in rows]


def already_seen(conn: sqlite3.Connection, lid: str) -> bool:
    return conn.execute("SELECT 1 FROM seen_listings WHERE id = ?", (lid,)).fetchone() is not None


def mark_seen_many(conn: sqlite3.Connection, lid_list: list[str]) -> None:
    if not lid_list:
        return
    conn.executemany(
        "INSERT OR IGNORE INTO seen_listings (id) VALUES (?)",
        ((lid,) for lid in lid_list),
    )
    conn.commit()


def parse_price(price_str: str) -> int:
    if not price_str:
        return 999999
    digits = re.sub(r"[^\d]", "", str(price_str))
    if not digits:
        return 999999
    val = int(digits)
    if "week" in str(price_str).lower() or "pw" in str(price_str).lower():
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
    digits = re.sub(r"[^\d]", "", beds_str)
    if not digits:
        return 1
    return max(1, int(digits))


def send_telegram(text: str, chat_ids: list[int], log: logging.Logger) -> bool:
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
            time.sleep(0.2)
        except Exception as exc:
            log.error("Failed delivery to user %s: %s", cid, exc)
    return success
