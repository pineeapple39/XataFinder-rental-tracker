import telebot
import sqlite3
from pathlib import Path

BOT_TOKEN = "YOUR_TELEGRAM_BOT_TOKEN" # Or pull from your config/env

bot = telebot.TeleBot(BOT_TOKEN)
DB_PATH = Path(__file__).resolve().parent / "seen.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS bot_settings (
            key    TEXT PRIMARY KEY,
            value  TEXT
        )
    """)
    conn.commit()
    conn.close()

def update_url(url_str):
    conn = sqlite3.connect(DB_PATH)
    conn.execute("INSERT OR REPLACE INTO bot_settings (key, value) VALUES ('target_url', ?)", (url_str,))
    conn.commit()
    conn.close()

def get_current_url():
    conn = sqlite3.connect(DB_PATH)
    res = conn.execute("SELECT value FROM bot_settings WHERE key = 'target_url'").fetchone()
    conn.close()
    return res[0] if res else None

@bot.message_handler(commands=['start', 'status'])
def send_status(message):
    current = get_current_url()
    if current:
        text = f"🚀 **Daft Alert Bot is Live!**\n\nMonitoring URL:\n`{current}`\n\nPaste a new Daft search URL at any time to change targets."
    else:
        text = "👋 **Welcome!**\n\nI don't have a target URL yet. Go to Daft.ie, apply your filters/prices/shapes, copy the URL, and paste it here!"
    bot.send_message(message.chat.id, text, parse_mode="Markdown")

@bot.message_handler(func=lambda message: "daft.ie/property-for-rent" in message.text)
def handle_url_drop(message):
    raw_url = message.text.strip().split("\n")[0] # Grab first line if copy-pasted weirdly
    
    # Ensure it forces chronological sorting so new matches hit page 1
    if "sort=publishDateDesc" not in raw_url:
        separator = "&" if "?" in raw_url else "?"
        raw_url = f"{raw_url}{separator}sort=publishDateDesc"
        
    update_url(raw_url)
    bot.send_message(
        message.chat.id, 
        f"✅ **Target Updated!**\n\nI am now tracking your custom search layout. Fresh listings will trigger alerts instantly.",
        parse_mode="Markdown"
    )

if __name__ == "__main__":
    init_db()
    print("🤖 Telegram active monitor online...")
    bot.infinity_polling()
