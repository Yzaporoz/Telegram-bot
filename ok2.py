import os
import json
import asyncio
import feedparser
import requests
import logging
import hashlib
from datetime import datetime
import locale
from apscheduler.schedulers.asyncio import AsyncIOScheduler
import httpx
from dotenv import load_dotenv
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    ContextTypes,
    MessageHandler,
    filters 
)
from openai import OpenAI
from bs4 import BeautifulSoup
# ===================== ЛОГИ =====================
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)
load_dotenv()

try:
    locale.setlocale(locale.LC_TIME, "uk_UA.UTF-8")
except locale.Error:
    logger.warning("uk_UA.UTF-8 locale not available, using default")

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = 744788540
CHANNEL_ID = os.getenv("CHANNEL_ID")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
TIMEZONE = os.getenv("TIMEZONE", "Europe/Kyiv")

client = OpenAI(api_key=OPENAI_API_KEY)
DATA_FILE = "data.json"
PENDING_POSTS = {}
CHANNEL_MENTION = "@smart_News2026"

# ===================== AIR ALERT =====================
AIR_ALERT_URL = "https://api.ukrainealarm.com/api/v3/alerts/active"

AIR_ALERT_HEADERS = {
    "X-API-Key": "37c239bf:6586807cdd052ec1c67af085548da7e9", # Перевірте, чи не забанили сам ключ
    "Accept": "application/json",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

AIR_ALERT_DISTRICTS = [
    "Вишгородський",
    "Бучанський",
    "Обухівський",
    "Фастівський",
    "Білоцерківський",
    "Бориспільський",
    "Броварський"
]

last_air_alert_state = None

# ===================== PROMPTS =====================
BASE_SYSTEM_PROMPT = """Ти Telegram-бот.
Мова: українська.
Стиль: дружній Telegram.
Пиши коротко, без води.
Формат: читабельні абзаци.
1–2 емодзі, де доречно.
Уникай Росії та пов’язаних з нею персон.
Не використовуй слова на кшталт 'ось', 'тримай', 'пропоную'.
Надсилай тільки заголовок обгорнутий жирним тегом <b>, і контент.
КРИТИЧНО ВАЖЛИВО:
— Заборонено вигадувати будь-які факти, дати, події або осіб.
— Якщо інформація не є абсолютно достовірною і загальновизнаною — напиши, що точних даних немає.
— Не фантазуй і не заповнюй прогалини.
— Якщо сумніваєшся — КРАЩЕ НІЧОГО НЕ ПИСАТИ.
"""

NEWS_SYSTEM_PROMPT = """Ти SMM-редактор новин для Telegram.
Завдання: максимально точно передати зміст новини.
Правила:
1. Не змінюй контекст і факти.
2. Якщо новина іншою мовою — переклади її на українську.
3. Заголовок роби жирним тегом <b>, зберігаючи назву з оригіналу.
4. Робиш коротку читабельну вижимку для Telegram (1–3 абзаци).
5. Додавай доречні емодзі (1–2) для виділення емоцій та важливості.
6. Обов’язково додавай посилання на джерело в кінці.
7. Не додавай власні коментарі чи оцінки.
Надсилай тільки заголовок і текст посту, нічого більше.
"""

def today_str():
    return datetime.now().strftime("%d %B %Y")

# ===================== RSS FEEDS =====================
RSS_FEEDS = [
    "https://tsn.ua/rss/full.rss",
    "https://www.pravda.com.ua/rss/",
    "https://www.nasa.gov/rss/dyn/breaking_news.rss",
    "https://www.spacex.com/feeds/news.xml",
    "https://www.sciencedaily.com/rss/top/science.xml",
    "https://www.phys.org/rss-feed/news/space.xml",
    "https://www.esa.int/rssfeed/12032/Breaking_News",
    "https://rss.nytimes.com/services/xml/rss/nyt/HomePage.xml",
    "https://feeds.bbci.co.uk/news/world/rss.xml",
    "https://www.theguardian.com/world/rss",
    "https://www.reutersagency.com/feed/?best-topics=world",
    "https://www.telegraph.co.uk/rss.xml",
    "https://www.cnn.com/services/rss/",
    "https://www.aljazeera.com/xml/rss/all.xml",
    "https://www.nbcnews.com/id/3032091/device/rss/rss.xml",
    "https://www.washingtonpost.com/arcrss/world.xml",
    "https://www.forbes.com/real-time/feed2/",
    "https://www.whitehouse.gov/feed/",
    "https://www.mil.gov.ua/rss/feed/"
]

# ===================== DATA HANDLING =====================
def load_data():
    default_data = {
        "news": [], "history_used": [], "kyiv_used": [], "science_used": [],
        "quotes_used": [], "lifehack_used": [], "advice_used": [], "motivation_used": [], "horoscope_used": []
    }
    if not os.path.exists(DATA_FILE):
        return default_data
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        for key in default_data:
            data.setdefault(key, default_data[key])
        return data
    except:
        return default_data

def save_data(data):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

# ===================== GPT ASK =====================
def gpt_ask(prompt, mode="default"):
    try:
        system_prompt = BASE_SYSTEM_PROMPT
        if mode == "news":
            system_prompt += "\n" + NEWS_SYSTEM_PROMPT

        resp = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt}
            ],
            timeout=30.0
        )
        return resp.choices[0].message.content.strip()
    except Exception as e:
        logger.error(f"GPT Error: {e}")
        return None

# ===================== CHECK NEWS =====================
async def check_news(app):
    data = load_data()
    headers = {'User-Agent': 'Mozilla/5.0'}
    for url in RSS_FEEDS:
        logger.info(f"Перевірка RSS: {url}")
        try:
            r = requests.get(url, headers=headers, timeout=15)
            feed = feedparser.parse(r.content)
            if not feed.entries:
                continue
            for entry in feed.entries[:5]:
                if entry.link in data["news"]:
                    continue
                logger.info(f"Нова новина знайдена: {entry.title}")
                prompt = (
                    f"Новина:\nЗаголовок: {entry.title}\nТекст: {getattr(entry, 'summary', entry.title)}\nПосилання: {entry.link}\n\n"
                    "Сформуй пост для Telegram за правилами промпту. Не змінюй зміст, переклади українською, додай жирний заголовок, 1–2 емодзі, коротку вижимку та посилання на джерело."
                )
                text = gpt_ask(prompt, mode="news")
                if not text:
                    continue
                pid = hashlib.md5(entry.link.encode()).hexdigest()[:10]
                PENDING_POSTS[pid] = {"text": text}
                kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ Опублікувати", callback_data=f"pub_{pid}"),
                                            InlineKeyboardButton("❌ Видалити", callback_data=f"del_{pid}")]])
                await app.bot.send_message(chat_id=ADMIN_ID, text=text, reply_markup=kb, parse_mode='HTML')
                data["news"].append(entry.link)
                save_data(data)
                await asyncio.sleep(1)
        except Exception as e:
            logger.error(f"RSS Error: {e}")

# ===================== MANUAL POST =====================
async def admin_manual_post(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    user_text = update.message.text_html
    if not user_text or user_id != ADMIN_ID:
        return
    pid = "manual_" + hashlib.md5(user_text.encode()).hexdigest()[:8]
    PENDING_POSTS[pid] = {"text": user_text}
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ Опублікувати", callback_data=f"pub_{pid}"),
                                InlineKeyboardButton("❌ Видалити", callback_data=f"del_{pid}")]])
    await update.message.reply_text(f"<b>Ваш пост з форматуванням готовий:</b>\n\n{user_text}", reply_markup=kb, parse_mode='HTML', disable_web_page_preview=True)

# ===================== CALLBACK =====================
async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if "_" not in query.data:
        return
    action, pid = query.data.split("_", 1)
    if action == "pub" and pid in PENDING_POSTS:
        final_text = f"{PENDING_POSTS[pid]['text']}\n\n🔔 <a href='https://t.me/smart_News2026'>Підписатись</a>"
        await context.bot.send_message(chat_id=CHANNEL_ID, text=final_text, parse_mode='HTML', disable_web_page_preview=True)
        del PENDING_POSTS[pid]
    elif action == "del" and pid in PENDING_POSTS:
        del PENDING_POSTS[pid]
    try:
        await query.message.delete()
    except Exception as e:
        logger.error(f"Error deleting admin message: {e}")

# ===================== REPEAT CHECK =====================
def is_repeated(text, category):
    data = load_data()
    used = data.get(category, [])
    for item in used:
        if item.lower() in text.lower() or text.lower() in item.lower():
            return True
    used.append(text)
    data[category] = used[-50:]
    save_data(data)
    return False

# ===================== DAILY JOB =====================
async def daily_job(app, prompt, is_person=False, is_horoscope=False, category=None):
    logger.info(f"Виконується завдання: {prompt[:50]}...")
    today = today_str()

    if is_person:
        now = datetime.now()
        month = int(now.strftime("%m"))
        day = int(now.strftime("%d"))
        wiki_url = f"https://en.wikipedia.org/wiki/{month}_{day}"
        try:
            r = requests.get(wiki_url, timeout=10)
            soup = BeautifulSoup(r.text, "html.parser")
            birth_section = soup.find("span", id="Births")
            people_list = []
            if birth_section:
                ul = birth_section.find_next("ul")
                for li in ul.find_all("li")[:15]:
                    text = li.get_text()
                    if "Russia" not in text and "Soviet" not in text:
                        people_list.append(text)
            if people_list:
                prompt = (
                    f"Сьогодні {day}.{month}. Обери одну відому особу, яка народилася САМЕ В ЦЕЙ ДЕНЬ. "
                    "Будь-яка країна, не пов’язана з РФ. Зроби короткий опис 1–2 речення. "
                    "Заголовок обовʼязково жирним тегом <b>.\n\nСписок людей:\n" + "\n".join(people_list)
                )
        except Exception as e:
            logger.error(f"Wikipedia fetch error: {e}")
            return
    elif is_horoscope:
        prompt = f"Зроби гороскоп на сьогодні — {today} — для усіх 12 знаків зодіаку. Назва знаку жирним і з емодзі. 1–2 речення на знак."
    else:
        prompt = prompt.replace("{today}", today)
    prompt += f"\n\nСьогоднішній стиль: {datetime.now().strftime('%A %H:%M')}."
    prompt += "\nВикористай новий ракурс або подачу, щоб текст відрізнявся від попередніх днів."
    text = gpt_ask(prompt)
    if not text:
        return
    if category and is_repeated(text, category):
        logger.info(f"🔁 Повтор для категорії {category} — пропуск")
        return
    final_text = f"{text}\n\n🔔 <a href='https://t.me/smart_News2026'>Підписатись</a>"
    await app.bot.send_message(chat_id=CHANNEL_ID, text=final_text, parse_mode="HTML")

# ===================== MINUTE OF SILENCE =====================
async def send_minute_of_silence(app):
    await app.bot.send_message(chat_id=CHANNEL_ID, text="🇺🇦 <b>ХВИЛИНА МОВЧАННЯ</b>\n\n🔔 <a href='https://t.me/smart_News2026'>Підписатись</a>", parse_mode="HTML")

# ===================== AIR ALERT CHECK (UPDATED) =====================
async def check_air_alert(app):
    global last_air_alert_state

    # Максимально повні заголовки для імітації браузера
    headers = {
        "X-API-Key": "37c239bf:6586807cdd052ec1c67af085548da7e9",
        "Accept": "application/json, text/plain, */*",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
        "Accept-Language": "uk-UA,uk;q=0.9,en-US;q=0.8,en;q=0.7",
        "Origin": "https://api.ukrainealarm.com",
        "Referer": "https://api.ukrainealarm.com/",
        "Sec-Ch-Ua": '"Chromium";v="122", "Not(A:Brand";v="24", "Google Chrome";v="122"',
        "Sec-Ch-Ua-Mobile": "?0",
        "Sec-Ch-Ua-Platform": '"Windows"',
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin"
    }

    try:
        # Створюємо клієнт з налаштуваннями лімітів
        async with httpx.AsyncClient(
            timeout=20.0, 
            follow_redirects=True,
            limits=httpx.Limits(max_connections=5)
        ) as client:
            r = await client.get(AIR_ALERT_URL, headers=headers)
            
            if r.status_code == 403:
                # Якщо знову 403 — захист Cloudflare не пропускає IP сервера
                logger.error("❌ Cloudflare блокує IP сервера (403). Потрібен проксі або інше API.")
                return
            elif r.status_code != 200:
                logger.error(f"⚠️ API Error {r.status_code}: {r.text[:100]}")
                return

            alerts = r.json()
    except Exception as e:
        logger.error(f"🚨 Помилка запиту тривоги: {e}")
        return

    # Логіка обробки (Київ та область)
    kyiv_city = False
    kyiv_region = []

    for alert in alerts:
        title = alert.get("locationTitle", "")
        # Перевірка на місто Київ (щоб не плутати з областю)
        if "Київ" in title and "область" not in title.lower() and "област" not in title.lower():
            kyiv_city = True
        
        for d in AIR_ALERT_DISTRICTS:
            if d in title:
                kyiv_region.append(d)

    # Повідомлення про зміни
    if kyiv_city:
        if last_air_alert_state != "kyiv_on":
            last_air_alert_state = "kyiv_on"
            await app.bot.send_message(chat_id=CHANNEL_ID, text="🚨 <b>В м. Київ оголошено повітряну тривогу!</b>", parse_mode="HTML")
    elif kyiv_region:
        if last_air_alert_state != "region_on":
            last_air_alert_state = "region_on"
            dist_text = "\n• ".join(sorted(set(kyiv_region)))
            await app.bot.send_message(chat_id=CHANNEL_ID, text=f"🚨 <b>Київська область: тривога!</b>\n\n📍 Райони:\n• {dist_text}", parse_mode="HTML")
    else:
        if last_air_alert_state and last_air_alert_state != "off":
            last_air_alert_state = "off"
            await app.bot.send_message(chat_id=CHANNEL_ID, text="✅ <b>Відбій повітряної тривоги.</b>", parse_mode="HTML")
# ===================== HEARTBEAT =====================
async def heartbeat():
    while True:
        logger.info("💓 Бот працює і слухає події...")
        await asyncio.sleep(30)

# ===================== MAIN =====================
async def main():
    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, admin_manual_post), group=-1)

    # --- scheduler ---
    sch = AsyncIOScheduler(timezone=TIMEZONE)
    sch.add_job(check_news, "interval", minutes=15, args=[app])

    tasks = [
        (7, 0, "Корисний сніданок: ідея швидкого сніданку або енергетичної закуски, 2–3 речення, з емодзі 🍳🥑", "lifehack_used"),
        (7, 30, "Гороскоп на сьогодні - {today}: коротко по кожному знаку (1–2 речення), мотиваційний заклик ✨", "horoscope_used"),
        (8, 0, "Яке сьогодні свято в Україні - {today}. (2026 рік, офіційні та неофіційні)", None),
        (8, 30, "Видатна персона дня - {today} (будь-яка країна, не пов’язана з РФ) + коротко", None),
        (9, 30, "Сьогодні в історії — {today}. Наведи ОДИН РЕАЛЬНИЙ, ЗАГАЛЬНОВІДОМИЙ історичний факт з України або світу, який зафіксований у підручниках або енциклопедіях. Вкажи точний рік. НЕ вигадуй. Якщо на цю дату немає загальновідомих подій — прямо так і напиши. 1–2 речення.", "history_used"),
        (10, 0, "Науковий факт дня: космос, біологія, технології, коротко і цікаво 🔬🚀", "science_used"),
        (11, 0, "Лайфхак дня: корисна порада для життя або роботи, 1–2 речення 💡", "lifehack_used"),
        (12, 0, "Цитата дня: мотиваційна або мудра, 1–2 речення 📝", "quotes_used"),
        (13, 0, "Порада по саморозвитку: психологія, ефективність, коротка порада 🧠", "advice_used"),
        (14, 0, "Саме в цей день {today} у минулому (НЕ СЬОГОДНІ) стався реальний винахід або відкриття ДО 2025 року. Вкажи рік, подію, імʼя винахідника або автора та країну (заборонено РФ та росіян). Факт має бути енциклопедичним. НЕ вигадуй. Якщо немає перевіряємого факту — нічого не пиши.", None),
        (15, 0, "Київ 100 років тому — {today}. Наведи реальний, задокументований факт з життя Києва приблизно 100 років тому (побут, культура, освіта, події). НЕ використовуй загальні фрази. НЕ повторюй теми транспорту та забудови. 1–2 речення.", "kyiv_used"),
        (17, 0, "Порада по здоров’ю / фітнес: проста вправа або порада по харчуванню 🏃‍♂️🥗", None),
        (18, 0, "Технології / новинки: гаджети, AI, космос – коротко і цікаво 🤖", None),
        (19, 10, "📖 Короткий вірш, або уривок вірша українського письменника + 1–2 речення про нього", None),
        (20, 0, "Мотивація на завтра: цитата або коротка історія успіху, 1–2 речення 💪", "motivation_used"),
        (21, 0, "Рефлексія дня: підсумок дня, питання до підписників 'Що вдалося сьогодні зробити?' 🤔", None)
    ]

    for h, m, pr, cat in tasks:
        sch.add_job(daily_job, "cron", hour=h, minute=m, args=[app, pr, h==8 and m==30, h==7 and m==30, cat])

        # Фільм на вихідні — пʼятниця 19:00
    sch.add_job(
        daily_job,
        "cron",
        day_of_week="fri",
        hour=19,
        minute=0,
        args=[app, "🎬 Гарний фільм на вихідні. Коротко, без спойлерів.", False, False, None]
    )

    # Хвилина мовчання — щодня о 09:00
    sch.add_job(
        send_minute_of_silence,
        "cron",
        hour=9,
        minute=0,
        args=[app]
    )

    # перевірка повітряної тривоги кожні 30 секунд
    sch.add_job(
        check_air_alert,
        "interval",
        seconds=30,
        args=[app]
    )
    
    # --- старт scheduler ---
    sch.start()

    # --- heartbeat ---
    asyncio.create_task(heartbeat())

    # --- запуск бота ---
    logger.info("--- БОТ ЗАПУЩЕНИЙ ---")
    await app.run_polling()
    

if __name__ == "__main__":
    import nest_asyncio
    nest_asyncio.apply()  # дозволяє вкладений event loop
    import asyncio

    loop = asyncio.get_event_loop()
    loop.create_task(main())  # запускаємо main як таску
    loop.run_forever()        # навічно слухаємо loop