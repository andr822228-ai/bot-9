import os
import logging
import sqlite3
import threading
from flask import Flask
from telegram import (
    Update, KeyboardButton, ReplyKeyboardMarkup, ReplyKeyboardRemove,
    InlineKeyboardMarkup, InlineKeyboardButton
)
from telegram.ext import (
    ApplicationBuilder, CommandHandler, MessageHandler, CallbackQueryHandler,
    ContextTypes, filters
)

# ========== НАЛАШТУВАННЯ ==========
TOKEN = os.getenv("BOT_TOKEN")  # Додай BOT_TOKEN у змінні середовища
if not TOKEN:
    raise RuntimeError("BOT_TOKEN environment variable not set")

ADMINS = [6582122671, 861941692]  # Міша і Андрій

DB_FILE = "bot.db"
logging.basicConfig(format="%(asctime)s - %(levelname)s - %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)

# Зберігає активні чат-пари: {admin_id: user_id, user_id: admin_id}
active_chats = {}
# Тимчасовий стан користувачів (awaiting datetime)
user_state = {}

# ========== БАЗА ДАНИХ ==========
def init_db():
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            first_name TEXT,
            last_name TEXT,
            username TEXT,
            phone TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS consultations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            datetime TEXT,
            created_at TEXT DEFAULT (datetime('now','localtime')),
            FOREIGN KEY(user_id) REFERENCES users(user_id)
        )
    """)
    conn.commit()
    conn.close()

def add_or_update_user(user_id, first_name, last_name, username, phone):
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO users (user_id, first_name, last_name, username, phone)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            first_name=excluded.first_name,
            last_name=excluded.last_name,
            username=excluded.username,
            phone=excluded.phone
    """, (user_id, first_name, last_name, username, phone))
    conn.commit()
    conn.close()

def add_consultation(user_id, datetime_text):
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("INSERT INTO consultations (user_id, datetime) VALUES (?, ?)", (user_id, datetime_text))
    conn.commit()
    conn.close()

def fetch_consultations():
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("""
        SELECT c.id, c.user_id, u.username, u.phone, c.datetime, c.created_at
        FROM consultations c
        LEFT JOIN users u ON u.user_id = c.user_id
        ORDER BY c.id DESC
    """)
    rows = cur.fetchall()
    conn.close()
    return rows

def fetch_users():
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("SELECT user_id, first_name, last_name, username, phone FROM users ORDER BY user_id")
    rows = cur.fetchall()
    conn.close()
    return rows

# ========== FLASK (keep-alive для Replit) ==========
flask_app = Flask('')

@flask_app.route('/')
def home():
    return "Bot is running!"

def run_flask():
    flask_app.run(host='0.0.0.0', port=8080)

def start_keepalive():
    t = threading.Thread(target=run_flask, daemon=True)
    t.start()

# ========== Кнопки / меню ==========
def main_menu_markup():
    return ReplyKeyboardMarkup(
        [
            ["Контекстна реклама", "Створення сайту"],
            ["Консультації", "Додавання міток на карту"]
        ], resize_keyboard=True
    )

def service_options_markup():
    return ReplyKeyboardMarkup(
        [["Зв’язатися з адміністрацією"], ["Повернутись на головну"]], resize_keyboard=True
    )

# ========== Бот хендлери ==========
async def start_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    # Check if we have phone saved in DB
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("SELECT phone FROM users WHERE user_id = ?", (user.id,))
    row = cur.fetchone()
    conn.close()

    if row is None or not row[0]:
        # ask for contact
        kb = ReplyKeyboardMarkup([[KeyboardButton("Поділитися номером", request_contact=True)]],
                                 one_time_keyboard=True, resize_keyboard=True)
        await update.message.reply_text("Вітаю! Будь ласка, поділіться своїм номером телефону:", reply_markup=kb)
    else:
        await update.message.reply_text("Ласкаво просимо! Ось меню:", reply_markup=main_menu_markup())

async def contact_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    contact = update.message.contact
    user = update.effective_user
    phone = contact.phone_number
    add_or_update_user(user.id, user.first_name, user.last_name or "", user.username or "", phone)

    # Надіслати повідомлення адміністраторам з кнопкою "Почати чат"
    for admin_id in ADMINS:
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("Почати чат", callback_data=f"startchat:{user.id}")]
        ])
        await context.bot.send_message(admin_id,
                                       f"📞 Новий користувач:\n"
                                       f"ID: {user.id}\n"
                                       f"Ім'я: {user.full_name}\n"
                                       f"Username: @{(user.username or '-')}\n"
                                       f"Телефон: {phone}",
                                       reply_markup=kb)

    await update.message.reply_text("Дякуємо! Номер отримано.", reply_markup=main_menu_markup())

async def menu_text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # First — if sender is in an active chat, relay message instead of interpreting menu
    user_id = update.effective_user.id
    if user_id in active_chats:
        return await relay_message(update, context)

    text = (update.message.text or "").strip()
    if text == "Контекстна реклама":
        await update.message.reply_text("📢 Контекстна реклама допоможе швидко залучити клієнтів...\n\n",
                                        reply_markup=service_options_markup())
    elif text == "Створення сайту":
        await update.message.reply_text("💻 Створимо сучасний сайт під ваш бізнес...\n\n",
                                        reply_markup=service_options_markup())
    elif text == "Додавання міток на карту":
        await update.message.reply_text("🗺️ Додаємо мітки у Google Maps для вашого бізнесу...\n\n",
                                        reply_markup=service_options_markup())
    elif text == "Консультації":
        await update.message.reply_text(
            "💬 На консультації я поділюсь простими порадами, як вести профіль у Google Maps та самостійно просувати свою мітку, щоб вас легко знаходили клієнти."
        )
        await update.message.reply_text("Вкажіть бажану дату та час (наприклад: 15.08 14:00):", reply_markup=ReplyKeyboardRemove())
        user_state[user_id] = "awaiting_datetime"
    elif text == "Зв’язатися з адміністрацією":
        # User wants admin contact: notify admins
        await update.message.reply_text("Запит на зв'язок відправлено адміністрації. Очікуйте відповіді.", reply_markup=main_menu_markup())
        for admin_id in ADMINS:
            await context.bot.send_message(admin_id,
                                           f"📩 Користувач хоче зв'язатися:\nID: {user_id}\nІм'я: {update.effective_user.full_name}")
    elif text == "Повернутись на головну":
        await update.message.reply_text("Ось головне меню:", reply_markup=main_menu_markup())
    else:
        # If awaiting datetime for consultation
        if user_state.get(user_id) == "awaiting_datetime":
            datetime_text = text
            add_consultation(user_id, datetime_text)
            user_state[user_id] = None
            await update.message.reply_text("Дякуємо! Ми отримали ваш запит на консультацію.", reply_markup=main_menu_markup())
            for admin_id in ADMINS:
                await context.bot.send_message(admin_id,
                                               f"🗓 Нова заявка на консультацію:\nКористувач ID: {user_id}\n"
                                               f"Ім'я: {update.effective_user.full_name}\nДата/час: {datetime_text}")
        else:
            await update.message.reply_text("Невідома команда. Оберіть опцію з меню.", reply_markup=main_menu_markup())

# Callback from admin "Почати чат" button
async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    if data.startswith("startchat:"):
        admin_id = query.from_user.id
        if admin_id not in ADMINS:
            await query.edit_message_text("У вас немає доступу.")
            return
        try:
            user_id = int(data.split(":", 1)[1])
        except Exception:
            await query.edit_message_text("Некоректні дані.")
            return

        # Start chat pair
        active_chats[admin_id] = user_id
        active_chats[user_id] = admin_id

        await context.bot.send_message(admin_id, f"✅ Чат з користувачем {user_id} розпочато. Пиши повідомлення. Для завершення напишіть 'завершити чат'.")
        await context.bot.send_message(user_id, "👋 Адміністратор почав чат з вами. Ви можете писати. Для завершення напишіть 'завершити чат'.")

        # Edit original admin notification message optionally
        await query.edit_message_text("Чат запущено ✅")

# Relay any kind of message (text, photo, document, audio, voice, video, etc.)
async def relay_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    sender = update.effective_user
    sender_id = sender.id
    if sender_id not in active_chats:
        # Not in active chat
        return

    target_id = active_chats[sender_id]

    # If user typed "завершити чат" -> end both sides
    text = (update.message.text or "").strip().lower() if update.message.text else ""
    if text == "завершити чат":
        # notify both sides
        await context.bot.send_message(target_id, "Чат завершено.")
        await context.bot.send_message(sender_id, "Чат завершено.")
        # remove both entries safely
        other = active_chats.get(sender_id)
        for k in (sender_id, other):
            if k in active_chats:
                del active_chats[k]
        return

    # try to copy message (works for many media types)
    try:
        await context.bot.copy_message(chat_id=target_id,
                                       from_chat_id=sender_id,
                                       message_id=update.message.message_id)
    except Exception as e:
        logger.exception("Помилка при пересиланні повідомлення: %s", e)
        # fallback: if text exists, send text
        if update.message.text:
            await context.bot.send_message(target_id, update.message.text)
        else:
            await context.bot.send_message(sender_id, "Не вдалося переслати це повідомлення.")

# Admin commands
async def consultations_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id not in ADMINS:
        await update.message.reply_text("⛔ У вас немає доступу до цієї команди.")
        return
    rows = fetch_consultations()
    if not rows:
        await update.message.reply_text("📭 Немає записів на консультації.")
        return
    lines = ["📋 Список консультацій (останні):"]
    for r in rows:
        c_id, u_id, username, phone, dt, created_at = r
        uname = username if username else "-"
        lines.append(f"#{c_id} | user_id:{u_id} | @{uname} | {phone or '-'} | {dt} | added: {created_at}")
    await update.message.reply_text("\n".join(lines))

async def users_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id not in ADMINS:
        await update.message.reply_text("⛔ У вас немає доступу до цієї команди.")
        return
    rows = fetch_users()
    if not rows:
        await update.message.reply_text("База користувачів порожня.")
        return
    lines = ["👥 Користувачі:"]
    for r in rows:
        u_id, first, last, uname, phone = r
        name = (first or "") + (" " + last if last else "")
        lines.append(f"{u_id} | {name.strip()} | @{(uname or '-')} | {phone or '-'}")
    await update.message.reply_text("\n".join(lines))

# ========== СТАРТ БОТА ==========
def main():
    init_db()
    start_keepalive()

    app = ApplicationBuilder().token(TOKEN).build()

    # Commands
    app.add_handler(CommandHandler("start", start_handler))
    app.add_handler(CommandHandler("consultations", consultations_command))
    app.add_handler(CommandHandler("users", users_command))

    # Contact (phone) handler
    app.add_handler(MessageHandler(filters.CONTACT, contact_handler))

    # Callback query (admin buttons)
    app.add_handler(CallbackQueryHandler(callback_handler))

    # Message handlers:
    # Relay handler must be checked first for active chats — but our menu handler checks active_chats itself.
    # For simplicity, route all text to menu_text_handler which delegates to relay if active.
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, menu_text_handler))

    # For non-text (photos, docs, audio, voice, video...) we want to relay if in chat.
    app.add_handler(MessageHandler(~filters.TEXT & ~filters.COMMAND, relay_message))

    logger.info("Запуск бота...")
    app.run_polling()

if __name__ == "__main__":
    main()
