import os
import re
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

API_URL = (
    "https://gateway.daft.ie/api/v2/ads/listings"
    "?mediaSizes=size720x480&mediaSizes=size72x52"
)

# ── Filters ───────────────────────────────────────────────────────────────────
MAX_PRICE = 2500
MIN_BEDS = 2
MAX_BEDS = 2

# Case-insensitive, matched against listing["title"]
ALLOWED_AREAS = [
    "dublin 4", "dublin 6", "ranelagh", "rathmines",
    "ballsbridge", "donnybrook", "sandymount", "ringsend",
]

# ── Helpers ───────────────────────────────────────────────────────────────────
def parse_price(price_val) -> int | None:
    """Extract integer from strings like 'From €2,315 per month' or raw ints."""
    if isinstance(price_val, (int, float)):
        return int(price_val)
    if not price_val:
        return None
    cleaned = str(price_val).replace(",", "")
    match = re.search(r"\d+", cleaned)
    return int(match.group()) if match else None

def parse_beds(beds_val) -> list[int]:
    """Return all bed counts safely handling both text variations and raw numbers."""
    if isinstance(beds_val, (int, float)):
        return [int(beds_val)]
    if not beds_val:
        return []
    
    beds_str = str(beds_val).strip().lower()
    if beds_str == "studio":
        return [0]
    return [int(n) for n in re.findall(r"\d+", beds_str)]