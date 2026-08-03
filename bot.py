import telebot
import sqlite3

from config import BOT_TOKEN, DB_PATH

bot = telebot.TeleBot(BOT_TOKEN)

def init_db():
    conn = sqlite3.connect(DB_PATH)
    # Core settings table
    conn.execute("""
        CREATE TABLE IF NOT EXISTS bot_settings (
            key    TEXT PRIMARY KEY,
            value  TEXT
        )
    """)
    # NEW: Table to hold everyone who presses start
    conn.execute("""
        CREATE TABLE IF NOT EXISTS subscribers (
            chat_id INTEGER PRIMARY KEY
        )
    """)
    conn.commit()
    conn.close()

def register_user(chat_id):
    conn = sqlite3.connect(DB_PATH)
    conn.execute("INSERT OR IGNORE INTO subscribers (chat_id) VALUES (?)", (chat_id,))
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
    # Automatically save the user's chat ID to the broadcast list
    register_user(message.chat.id)
    
    current = get_current_url()
    if current:
        text = f"🚀 **Daft Alert Bot is Live!**\n\nYou are now subscribed to alerts.\n\nMonitoring URL:\n`{current}`"
    else:
        text = "👋 **Welcome!**\n\nYou are subscribed! Paste a Daft search URL here to set the target configuration."
    bot.send_message(message.chat.id, text, parse_mode="Markdown")

@bot.message_handler(func=lambda message: "daft.ie/property-for-rent" in message.text)
def handle_url_drop(message):
    register_user(message.chat.id)
    raw_url = message.text.strip().split("\n")[0]
    
    if "sort=publishDateDesc" not in raw_url:
        separator = "&" if "?" in raw_url else "?"
        raw_url = f"{raw_url}{separator}sort=publishDateDesc"
        
    update_url(raw_url)
    bot.send_message(
        message.chat.id, 
        f"✅ **Target Updated for Everyone!**\n\nThe scanning engine has pivoted to your new URL preferences.",
        parse_mode="Markdown"
    )

def update_myhome_url(url_str):
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        "INSERT OR REPLACE INTO bot_settings (key, value) VALUES ('myhome_target_url', ?)",
        (url_str,),
    )
    conn.commit()
    conn.close()

@bot.message_handler(func=lambda message: "myhome.ie/rentals/" in message.text)
def handle_myhome_url_drop(message):
    register_user(message.chat.id)
    raw_url = message.text.strip().split("\n")[0]
    update_myhome_url(raw_url)
    bot.send_message(
        message.chat.id,
        "✅ **MyHome Target Updated!**\n\nThe MyHome scanner will use your new search URL.",
        parse_mode="Markdown",
    )

if __name__ == "__main__":
    init_db()
    print("🤖 Telegram multi-user broadcast monitor online...")
    bot.infinity_polling()
