"""
Telegram-бот: следит за ценами питомцев на star.pets (Adopt Me)
и пишет, когда цена <= твоего лимита.
Версия для бесплатного Render (Web Service).

Команды:
  /add <питомец> <макс. цена>   например: /add Shadow Dragon 25
  /list                         список слежений
  /remove <номер>               удалить слежение
  /check                        проверить прямо сейчас
  /debug                        что бот видит на сайте
"""
import os
import re
import json
import sqlite3
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
from bs4 import BeautifulSoup
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("starpets")

# ---------- НАСТРОЙКИ (переменные окружения на Render) ----------
BOT_TOKEN = os.environ["BOT_TOKEN"]
CHECK_INTERVAL = int(os.getenv("CHECK_INTERVAL", "90"))   # секунд
DATABASE_URL = os.getenv("DATABASE_URL", "")              # Postgres (например, Neon)

API_URL = os.getenv("API_URL", "")                        # JSON API сайта (если найдёте)
PAGE_URL = os.getenv("PAGE_URL", "https://star.pets/")
ITEM_SEL = os.getenv("ITEM_SEL", "")
NAME_SEL = os.getenv("NAME_SEL", "")
PRICE_SEL = os.getenv("PRICE_SEL", "")

SELF_URL = os.getenv("RENDER_EXTERNAL_URL", "")           # Render ставит сам

HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/124 Safari/537.36"}

# ---------- БАЗА ----------
# На бесплатном Render файлы стираются при перезапуске, поэтому
# слежения лучше хранить во внешней Postgres (DATABASE_URL).
PG = bool(DATABASE_URL)
if PG:
    import psycopg2
else:
    _lite = sqlite3.connect("watches.db", check_same_thread=False)


def _sql(s: str) -> str:
    return s if PG else s.replace("%s", "?")


def db_exec(sql: str, params=()):
    if PG:
        conn = psycopg2.connect(DATABASE_URL)
        try:
            with conn, conn.cursor() as cur:
                cur.execute(sql, params)
        finally:
            conn.close()
    else:
        _lite.execute(_sql(sql), params)
        _lite.commit()


def db_all(sql: str, params=()):
    if PG:
        conn = psycopg2.connect(DATABASE_URL)
        try:
            with conn, conn.cursor() as cur:
                cur.execute(sql, params)
                return cur.fetchall()
        finally:
            conn.close()
    return _lite.execute(_sql(sql), params).fetchall()


db_exec(f"""CREATE TABLE IF NOT EXISTS watches(
    id {'SERIAL' if PG else 'INTEGER'} PRIMARY KEY {'' if PG else 'AUTOINCREMENT'},
    chat_id BIGINT, name TEXT, max_price DOUBLE PRECISION, last_notified DOUBLE PRECISION)""")


# ---------- ПАРСИНГ САЙТА ----------
def to_price(value):
    if isinstance(value, (int, float)):
        return float(value)
    m = re.search(r"\d+(?:[.,]\d+)?", str(value))
    return float(m.group().replace(",", ".")) if m else None


def walk_json(node, out):
    """Ищет в произвольном JSON объекты, где есть и название, и цена."""
    if isinstance(node, dict):
        name = next((node[k] for k in ("name", "title", "petName") if isinstance(node.get(k), str)), None)
        price = next((node[k] for k in ("price", "cost", "amount") if k in node), None)
        if name and price is not None and to_price(price) is not None:
            out.append({"name": name, "price": to_price(price)})
        for v in node.values():
            walk_json(v, out)
    elif isinstance(node, list):
        for v in node:
            walk_json(v, out)


async def fetch_items() -> list:
    async with httpx.AsyncClient(headers=HEADERS, timeout=30, follow_redirects=True) as c:
        if API_URL:
            r = await c.get(API_URL)
            r.raise_for_status()
            items = []
            walk_json(r.json(), items)
            return items

        r = await c.get(PAGE_URL)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        items = []
        if not (ITEM_SEL and NAME_SEL and PRICE_SEL):
            # Автопоиск: данные, встроенные в страницу (__NEXT_DATA__ и т.п.)
            for sc in soup.find_all("script"):
                txt = (sc.string or sc.get_text() or "").strip()
                if txt[:1] in ("{", "["):
                    try:
                        walk_json(json.loads(txt), items)
                    except ValueError:
                        pass
            return items
        for card in soup.select(ITEM_SEL):
            n, p = card.select_one(NAME_SEL), card.select_one(PRICE_SEL)
            if n and p and to_price(p.get_text()) is not None:
                items.append({"name": n.get_text(strip=True), "price": to_price(p.get_text())})
        return items


# ---------- ЛОГИКА ----------
async def run_check(app: Application, only_chat=None) -> int:
    items = await fetch_items()
    sent = 0
    rows = db_all("SELECT id, chat_id, name, max_price, last_notified FROM watches")
    for wid, chat_id, name, max_price, last in rows:
        if only_chat and chat_id != only_chat:
            continue
        matches = [i for i in items if name.lower() in i["name"].lower() and i["price"] <= max_price]
        if not matches:
            db_exec("UPDATE watches SET last_notified=NULL WHERE id=%s", (wid,))
            continue
        best = min(matches, key=lambda i: i["price"])
        if last is None or best["price"] < last:   # не спамим одной и той же ценой
            await app.bot.send_message(
                chat_id,
                f"🔥 {best['name']} сейчас {best['price']:g} (твой лимит {max_price:g})\n{PAGE_URL}")
            db_exec("UPDATE watches SET last_notified=%s WHERE id=%s", (best["price"], wid))
            sent += 1
    return sent


async def job(context: ContextTypes.DEFAULT_TYPE):
    try:
        await run_check(context.application)
    except Exception as e:
        log.exception("Ошибка проверки: %s", e)


async def keepalive(context: ContextTypes.DEFAULT_TYPE):
    """Пинг своего адреса, чтобы бесплатный Render не засыпал."""
    if not SELF_URL:
        return
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            await c.get(SELF_URL.rstrip("/") + "/health")
    except Exception as e:
        log.warning("keepalive: %s", e)


async def start(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await u.message.reply_text(
        "Привет! Команды:\n/add <питомец> <макс. цена>\n/list\n/remove <номер>\n/check\n/debug")


async def add(u: Update, c: ContextTypes.DEFAULT_TYPE):
    if len(c.args) < 2 or to_price(c.args[-1]) is None:
        return await u.message.reply_text("Пример: /add Shadow Dragon 25")
    price, name = to_price(c.args[-1]), " ".join(c.args[:-1])
    db_exec("INSERT INTO watches(chat_id, name, max_price) VALUES(%s,%s,%s)",
            (u.effective_chat.id, name, price))
    await u.message.reply_text(f"✅ Слежу за «{name}», напишу при цене ≤ {price:g}")


async def list_(u: Update, c: ContextTypes.DEFAULT_TYPE):
    rows = db_all("SELECT id, name, max_price FROM watches WHERE chat_id=%s", (u.effective_chat.id,))
    text = "\n".join(f"{i}. {n} — до {p:g}" for i, n, p in rows) or "Список пуст"
    await u.message.reply_text(text)


async def remove(u: Update, c: ContextTypes.DEFAULT_TYPE):
    if not c.args or not c.args[0].isdigit():
        return await u.message.reply_text("Пример: /remove 3")
    db_exec("DELETE FROM watches WHERE id=%s AND chat_id=%s", (int(c.args[0]), u.effective_chat.id))
    await u.message.reply_text("Удалено")


async def debug(u: Update, c: ContextTypes.DEFAULT_TYPE):
    try:
        items = await fetch_items()
        if not items:
            return await u.message.reply_text(
                "Цены на странице не нашёл (скорее всего, сайт грузит их скриптом). "
                "Нужен API_URL или селекторы.")
        sample = "\n".join(f"{i['name']} — {i['price']:g}" for i in items[:8])
        await u.message.reply_text(f"Нашёл позиций: {len(items)}\n{sample}")
    except Exception as e:
        await u.message.reply_text(f"Ошибка: {e}")


async def check(u: Update, c: ContextTypes.DEFAULT_TYPE):
    try:
        n = await run_check(c.application, u.effective_chat.id)
        await u.message.reply_text("Проверил. " + ("Отправил уведомления выше." if n else "Пока ничего подходящего."))
    except Exception as e:
        await u.message.reply_text(f"Ошибка: {e}")


# ---------- МИНИ-СЕРВЕР ДЛЯ RENDER ----------
class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


def start_web():
    port = int(os.getenv("PORT", "10000"))
    server = HTTPServer(("0.0.0.0", port), Health)
    threading.Thread(target=server.serve_forever, daemon=True).start()


def main():
    start_web()   # Render ждёт, что сервис слушает порт
    app = Application.builder().token(BOT_TOKEN).build()
    for name, fn in [("start", start), ("add", add), ("list", list_), ("remove", remove),
                     ("check", check), ("debug", debug)]:
        app.add_handler(CommandHandler(name, fn))
    app.job_queue.run_repeating(job, interval=CHECK_INTERVAL, first=10)
    app.job_queue.run_repeating(keepalive, interval=600, first=60)
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
