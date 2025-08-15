import asyncio
import logging
import os
import re
import random
import math
from datetime import datetime, timedelta

import aiosqlite
from aiogram import Bot, Dispatcher, executor, types
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove, ForceReply
from aiogram.utils.exceptions import Throttled
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.cron import CronTrigger
from dotenv import load_dotenv
import pytz
import json

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")
DB_PATH = os.getenv("DB_PATH", os.path.join(os.path.dirname(__file__), "questbuddy.sqlite"))
if os.path.dirname(DB_PATH):
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN, parse_mode=types.ParseMode.HTML)
dp = Dispatcher(bot)
scheduler = AsyncIOScheduler()

LOCAL_TZ = pytz.timezone("Europe/Moscow")

HOUSES = ["Гриффиндор", "Слизерин", "Когтевран", "Пуффендуй"]

STORY = [
    "Глава 1. Ночной коридор пахнет чернилами и свитками. Шёпот зовёт к подвигам.",
    "Глава 2. Перо Решимости царапает список дел: короткие строки, большие эффекты.",
    "Глава 3. Завхоз Залипалов ворчит, но Блиц-Фокус на 5 минут — законная магия.",
    "Глава 4. Пожиратель Сроков питается просрочками. Закроем кормушку.",
    "Глава 5. Иллюминатор Воли показывает путь: один шаг — и страх скукожился.",
    "Глава 6. Заклятие Систематизации шуршит бумагами — приятный шум победы.",
    "Глава 7. Архиварх Недели поднимает клинок: ключевые дела — его слабость.",
    "Глава 8. Легенда о Клипсе Внимания: её слышат те, кто доводит начатое.",
    "Глава 9. Три простых чары: Таймер, Тихий режим, Стакан воды — и хаос пляшет в углу.",
    "Глава 10. Факультетский баннер сияет. Сильнее становятся делом, а не словами.",
]

TIPS = [
    "День 1: Ставь микрошаг: 2 минуты — это тоже магия.",
    "День 2: Пиши задачи как глагол + объект: «Отправить счёт».",
    "День 3: Добавь дедлайн к 1 задаче — привяжем к времени.",
    "День 4: Проверяй чек-лист — самое лёгкое XP в Хогвартсе.",
    "День 5: Попробуй /panic — когда мозг говорит «позже».",
    "День 6: /focus 25 + вода = крит. урон по прокрастинации.",
    "День 7: Оцени неделю с совёнком — маленькое ревью рушит бардак.",
]

MOTIVATIONS = [
    "Мини-победа — тоже победа. +1 шаг к великому.",
    "Сделай 2 минуты сейчас. Завтра скажешь себе спасибо.",
    "Фокус — как заклинание: работает, если произнести. Начни тихо.",
    "Движение порождает мотивацию. Один шаг — и легче.",
    "Сегодня ты префект своей концентрации.",
    "Выдох. Один маленький шажок — и страх сдуло.",
    "5 минут фокуса > 50 минут метаний.",
    "Уменьши задачу в 10 раз. Начни.",
    "Два простых действия подряд — у тебя импульс.",
    "Ты не обязана хотеть — достаточно начать.",
    "Сделай чуть-чуть — и станет легче продолжать.",
]

FUN_MISSIONS = [
    "Секретный агент: выгляни в окно 60 сек и найди деталь, которую не замечала.",
    "Блиц-фокус: 3 минуты только на одно действие. Поехали.",
    "Левитируй хаос: переложи один предмет туда, где ему место.",
    "Оживи энергию: включи любимый трек на 90 сек и притоптывай.",
    "Магия воды: выпей стакан воды. Мозг любит гидратацию.",
]

RIDDLES = [
    ("Что всегда идёт, но никогда не приходит?", "завтра|будущее"),
    ("Становится мокрым, когда сушит. Что это?", "полотенце|полотенца"),
    ("У чего есть ключи, но нет замков, есть пространство, но нет комнаты?", "клавиатура"),
    ("Что можно сломать, не касаясь?", "обещание"),
]

# In-memory helpers
NEW_TASK_STATE = {}   # user_id -> dict
COLLECT_STATE = {}    # user_id -> {'mode': ...}
DRIP_MODE = set()     # user_ids
LAST_MOTI = {}        # user_id -> [last idxs]
INBOX_MODE = set()    # user_ids
AGGREG = {}           # user_id -> {'pending': [texts], 'job': job_id}
ALLY_CODES = {}       # code -> user_id

def level_from_xp(xp: int) -> int:
    return 1 + int(math.floor((max(0, xp)/130.0)**0.8))

def now_utc():
    return datetime.now(pytz.utc)

def to_local(dt_utc):
    return dt_utc.astimezone(LOCAL_TZ)

# --- DB & migrations ---
async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""CREATE TABLE IF NOT EXISTS users(
            user_id INTEGER PRIMARY KEY,
            created_ts INTEGER,
            xp INTEGER DEFAULT 0,
            gold INTEGER DEFAULT 0,
            hp INTEGER DEFAULT 100,
            streak INTEGER DEFAULT 0,
            last_done_date TEXT,
            house TEXT DEFAULT 'Гриффиндор',
            house_points INTEGER DEFAULT 0
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS tasks(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            text TEXT,
            created_ts INTEGER,
            due_ts INTEGER,
            status TEXT,
            priority INTEGER DEFAULT 0,
            points INTEGER DEFAULT 10
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS user_settings(
            user_id INTEGER PRIMARY KEY,
            auto_daily INTEGER DEFAULT 1,
            daily_h INTEGER DEFAULT 8,
            daily_m INTEGER DEFAULT 30,
            world TEXT DEFAULT 'hogwarts',
            extra_pre_rem INTEGER DEFAULT 0,
            streak_shield INTEGER DEFAULT 0,
            evening_on INTEGER DEFAULT 1,
            evening_h INTEGER DEFAULT 20,
            evening_m INTEGER DEFAULT 30,
            focus_cat TEXT
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS daily_items(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            date TEXT,
            key TEXT,
            title TEXT,
            done INTEGER DEFAULT 0,
            due_h INTEGER,
            due_m INTEGER
        )""")
        await db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS ux_daily ON daily_items(user_id, date, key)""")
        await db.execute("""CREATE TABLE IF NOT EXISTS boss_week(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            week TEXT,
            task_ids TEXT,
            deadline_ts INTEGER,
            done_flags TEXT,
            status TEXT
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS inventory(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            code TEXT,
            qty INTEGER DEFAULT 1
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS events(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            date TEXT,
            kind TEXT,
            payload TEXT
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS allies(
            user_id INTEGER,
            ally_id INTEGER,
            PRIMARY KEY(user_id, ally_id)
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS user_categories(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            name TEXT,
            emoji TEXT
        )""")
        await db.commit()
        # migrations: add category + done_ts if missing
        await migrate_add_column(db, "tasks", "category", "TEXT", default="'прочее'")
        await migrate_add_column(db, "tasks", "done_ts", "INTEGER", default="NULL")
        await migrate_add_column(db, "user_settings", "focus_cat", "TEXT", default="NULL")

async def migrate_add_column(db, table, column, coltype, default="NULL"):
    cur = await db.execute(f"PRAGMA table_info({table})")
    cols = [r[1] for r in await cur.fetchall()]
    if column not in cols:
        await db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {coltype} DEFAULT {default}")
        await db.commit()

# --- Categories defaults & helpers ---
DEFAULT_CATS = [
    ("Работа","💼"),
    ("Семья","👨‍👩‍👧"),
    ("Дом","🏠"),
    ("Хобби","🎨"),
    ("Здоровье","❤️"),
    ("Прочее","✨"),
]

async def ensure_default_categories(user_id:int):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT COUNT(*) FROM user_categories WHERE user_id=?", (user_id,))
        cnt = (await cur.fetchone())[0]
        if cnt == 0:
            for name, emoji in DEFAULT_CATS:
                await db.execute("INSERT INTO user_categories(user_id, name, emoji) VALUES (?,?,?)", (user_id, name, emoji))
            await db.commit()

async def list_categories(user_id:int):
    await ensure_default_categories(user_id)
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT name, emoji FROM user_categories WHERE user_id=? ORDER BY id ASC", (user_id,))
        return await cur.fetchall()

def normalize_cat(txt:str)->str:
    return re.sub(r"\s+","", txt.strip().lower())

def detect_category_from_text(user_id:int, text:str, cats):
    # #tag or [Категория] anywhere
    tags = re.findall(r"#([A-Za-zА-Яа-яёЁ_]+)", text)
    if tags:
        tag = normalize_cat(tags[0])
        for name, emoji in cats:
            if normalize_cat(name) == tag: return name
        return tags[0]
    br = re.findall(r"\[([^\]]{1,30})\]", text)
    if br:
        name = br[0].strip()
        for n,_ in cats:
            if normalize_cat(n)==normalize_cat(name): return n
        return name
    # keywords
    low = text.lower()
    mapping = {
        "работ": "Работа",
        "дом": "Дом",
        "семь": "Семья",
        "хоб": "Хобби",
        "здоров": "Здоровье",
    }
    for key, name in mapping.items():
        if key in low: return name
    return "Прочее"

async def get_settings(db, user_id: int):
    cur = await db.execute("SELECT user_id, auto_daily, daily_h, daily_m, world, extra_pre_rem, streak_shield, evening_on, evening_h, evening_m, focus_cat FROM user_settings WHERE user_id=?", (user_id,))
    row = await cur.fetchone()
    if not row:
        await db.execute("INSERT INTO user_settings(user_id) VALUES (?)", (user_id,))
        await db.commit()
        cur = await db.execute("SELECT user_id, auto_daily, daily_h, daily_m, world, extra_pre_rem, streak_shield, evening_on, evening_h, evening_m, focus_cat FROM user_settings WHERE user_id=?", (user_id,))
        row = await cur.fetchone()
    return row

async def set_settings(db, user_id: int, **kwargs):
    cols = []; vals=[]
    for k,v in kwargs.items():
        cols.append(f"{k}=?"); vals.append(v)
    vals.append(user_id)
    await db.execute(f"UPDATE user_settings SET {', '.join(cols)} WHERE user_id=?", tuple(vals))
    await db.commit()

# --- Utility ---
def moti_for(user_id: int):
    history = LAST_MOTI.get(user_id, [])
    choices = list(range(len(MOTIVATIONS)))
    choices = [i for i in choices if i not in history[-2:]]
    idx = random.choice(choices) if choices else random.randrange(len(MOTIVATIONS))
    history.append(idx)
    LAST_MOTI[user_id] = history[-5:]
    return MOTIVATIONS[idx]

async def smart_send(user_id: int, text: str, reply_markup=None):
    agg = AGGREG.setdefault(user_id, {"pending": [], "job": None})
    if "⏳ Через" in text:
        agg["pending"].append(text)
        if agg["job"] is None:
            run_at = to_local(now_utc()) + timedelta(seconds=60)
            job = scheduler.add_job(lambda: flush_aggregates(user_id), DateTrigger(run_date=run_at), name=f"agg:{user_id}")
            agg["job"] = job.id
        return
    await bot.send_message(user_id, text, reply_markup=reply_markup)

async def flush_aggregates(user_id: int):
    agg = AGGREG.get(user_id)
    if not agg or not agg["pending"]:
        return
    combined = "🔔 Напоминания:\n• " + "\n• ".join(agg["pending"][:6])
    AGGREG[user_id] = {"pending": [], "job": None}
    await bot.send_message(user_id, combined)

def checklist_kb(items):
    kb = InlineKeyboardMarkup(row_width=1)
    for iid, title, done in items:
        mark = "☑" if done else "☐"
        kb.add(InlineKeyboardButton(f"{mark} {title}", callback_data=f"chk:{iid}:{0 if done else 1}"))
    return kb

async def build_daily_for_user(user_id: int):
    local_today = to_local(now_utc()).date().isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        base = [
            ("breakfast", "Завтрак", 9, 0),
            ("lunch", "Обед", 14, 0),
            ("dinner", "Ужин", 19, 0),
            ("teeth_am", "Зубы — утро", 9, 5),
            ("teeth_pm", "Зубы — вечер", 22, 30),
            ("sleep_0030", "Лечь до 00:30", 0, 0),
        ]
        if to_local(now_utc()).day % 2 == 0:
            base.append(("wash_hair", "Вымыть голову", 10, 0))
        for key, title, h, m in base:
            await db.execute("""INSERT OR IGNORE INTO daily_items(user_id, date, key, title, due_h, due_m)
                                VALUES (?,?,?,?,?,?)""", (user_id, local_today, key, title, h, m))
        await db.commit()
        cur = await db.execute("""SELECT id, title, done FROM daily_items
                                  WHERE user_id=? AND date=? ORDER BY id ASC""", (user_id, local_today))
        items = await cur.fetchall()
    return items

async def send_daily_checklist(user_id: int):
    items = await build_daily_for_user(user_id)
    kb = checklist_kb(items)
    await smart_send(user_id, "📋 <b>Ежедневный чек-лист</b> (МСК):", reply_markup=kb)

# --- Schedules ---
def schedule_task_jobs(user_id: int, task_id: int, due_ts: int):
    due = datetime.fromtimestamp(due_ts, pytz.utc)
    pre30 = due - timedelta(minutes=30)
    if pre30 > now_utc():
        scheduler.add_job(prereminder_job, trigger=DateTrigger(run_date=pre30), args=[user_id, task_id, 30], name=f"pre30:{task_id}")
    if due > now_utc():
        scheduler.add_job(deadline_job, trigger=DateTrigger(run_date=due), args=[user_id, task_id], name=f"due:{task_id}")
    async def schedule_extra():
        async with aiosqlite.connect(DB_PATH) as db:
            st = await get_settings(db, user_id)
        if st[5] == 1:
            pre10 = due - timedelta(minutes=10)
            if pre10 > now_utc():
                scheduler.add_job(prereminder_job, trigger=DateTrigger(run_date=pre10), args=[user_id, task_id, 10], name=f"pre10:{task_id}")
    asyncio.create_task(schedule_extra())

def schedule_user_daily(user_id: int, hour: int, minute: int):
    for job in scheduler.get_jobs():
        if job.name == f"daily:{user_id}":
            job.remove()
    scheduler.add_job(lambda: daily_morning(user_id),
                      CronTrigger(hour=hour, minute=minute, timezone=LOCAL_TZ),
                      name=f"daily:{user_id}", replace_existing=True)

def schedule_weekly_boss(user_id: int):
    for job in scheduler.get_jobs():
        if job.name == f"boss_spawn:{user_id}":
            job.remove()
    scheduler.add_job(lambda: spawn_boss(user_id),
                      CronTrigger(day_of_week='mon', hour=9, minute=0, timezone=LOCAL_TZ),
                      name=f"boss_spawn:{user_id}", replace_existing=True)

def schedule_evening(user_id: int, h: int, m: int, enabled: bool):
    for job in scheduler.get_jobs():
        if job.name == f"evening:{user_id}":
            job.remove()
    if enabled:
        scheduler.add_job(lambda: evening_review(user_id),
                          CronTrigger(hour=h, minute=m, timezone=LOCAL_TZ),
                          name=f"evening:{user_id}", replace_existing=True)

async def ensure_schedules(user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        st = await get_settings(db, user_id)
    schedule_user_daily(user_id, st[2], st[3])
    schedule_weekly_boss(user_id)
    schedule_evening(user_id, st[8], st[9], st[7]==1)
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT id, due_ts FROM tasks WHERE user_id=? AND status='pending' AND due_ts IS NOT NULL AND due_ts > ?", (user_id, int(now_utc().timestamp())))
        rows = await cur.fetchall()
    for tid, due_ts in rows:
        schedule_task_jobs(user_id, tid, due_ts)

# --- Jobs ---
async def deadline_job(user_id: int, task_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT status, text FROM tasks WHERE id=?", (task_id,))
        row = await cur.fetchone()
        if row and row[0] == "pending":
            await db.execute("UPDATE tasks SET status='failed' WHERE id=?", (task_id,))
            await db.execute("UPDATE users SET hp = MAX(0, hp-7) WHERE user_id=?", (user_id,))
            await db.commit()
            await smart_send(user_id, f"⚠️ Квест <b>{row[1]}</b> просрочен. -7 HP. /plan")

async def prereminder_job(user_id: int, task_id: int, minutes: int):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT text, due_ts, status FROM tasks WHERE id=?", (task_id,))
        row = await cur.fetchone()
    if not row or row[2] != "pending":
        return
    text, due_ts, _ = row
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("✅ Сделано", callback_data=f"done:{task_id}"))
    await smart_send(user_id, f"⏳ Через {minutes} мин срок: <b>{text}</b>", reply_markup=kb)

# --- Morning flow ---
async def daily_morning(user_id: int):
    await ensure_default_categories(user_id)
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT user_id, created_ts, xp, gold, hp, streak, last_done_date, house, house_points FROM users WHERE user_id=?", (user_id,))
        u = await cur.fetchone()
        st = await get_settings(db, user_id)
    xp = u[2]; lvl = level_from_xp(xp); snippet = STORY[min(lvl-1, len(STORY)-1)]; house = u[7] or "Гриффиндор"
    # onboarding tip by account day
    days = 1
    if u[1]: days = max(1, int((now_utc().timestamp() - u[1]) // 86400) + 1)
    tip = TIPS[min(days-1, len(TIPS)-1)]
    await bot.send_message(user_id, f"🛡️ Утренний дозор\n🏰 Факультет: <b>{house}</b>\n📖 {snippet}\n💬 {moti_for(user_id)}\n📝 {tip}")
    await send_daily_checklist(user_id)
    await send_plan(user_id)
    await roll_house_event(user_id)
    COLLECT_STATE[user_id] = {'mode': 'work_list'}
    await bot.send_message(
        user_id,
        "📝 Рабочие задачи через запятую с сердечками приоритета и (опц.) категорией.\nПример: <i>Отчёт ❤️ [Работа], Позвонить 🧡 #Семья, Счёт 💛, Таблица 🤍 #Работа</i>",
        reply_markup=ForceReply(selective=True)
    )

async def roll_house_event(user_id: int):
    if random.random() < 0.30:
        until = to_local(now_utc()).replace(hour=12, minute=0, second=0, microsecond=0)
        payload = {"type":"double_house","until_ts": int(until.astimezone(pytz.utc).timestamp())}
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("INSERT INTO events(user_id, date, kind, payload) VALUES (?,?,?,?)",
                             (user_id, to_local(now_utc()).date().isoformat(), "house_bonus", json.dumps(payload)))
            await db.commit()
        await bot.send_message(user_id, "🏆 Кубок факультетов: до 12:00 очки факультету удваиваются! /cup")

# --- Commands ---
@dp.message_handler(commands=['start'])
async def cmd_start(message: types.Message):
    await init_db()
    await ensure_default_categories(message.from_user.id)
    await ensure_schedules(message.from_user.id)
    await message.answer(
        "Привет! Я <b>QuestBuddy</b> v7 — Hogwarts Edition.\n"
        "Помощь: <code>/help</code>\n"
        "Меню: <code>/menu</code> | Настройки: <code>/settings</code> | Категории: <code>/cats</code>"
    )

def main_menu():
    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    kb.add(KeyboardButton("🎯 Квест"), KeyboardButton("➕ Быстрая"))
    kb.add(KeyboardButton("📋 Чек-лист"), KeyboardButton("⏱️ Блиц 5"))
    return kb

@dp.message_handler(commands=['menu'])
async def cmd_menu(message: types.Message):
    await message.answer("Главное меню:", reply_markup=main_menu())

# Settings simplified from v6; reusing flags
def is_in_drip(user_id:int)->bool: return user_id in DRIP_MODE

def settings_kb(st, in_drip):
    auto = "🟢" if st[1]==1 else "⚪️"
    eve = "🟢" if st[7]==1 else "⚪️"
    extra = "🟢" if st[5]==1 else "⚪️"
    drip = "🟢" if in_drip else "⚪️"
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton(f"{auto} Автоплан", callback_data="set:auto:toggle"))
    kb.add(InlineKeyboardButton(f"{eve} Вечерний обзор", callback_data="set:evening:toggle"))
    kb.add(InlineKeyboardButton(f"{extra} Доп. пинг -10 мин", callback_data="set:extra:toggle"))
    kb.add(InlineKeyboardButton(f"{drip} Drip-режим", callback_data="set:drip:toggle"))
    kb.add(InlineKeyboardButton("🎯 Фокус-категория", callback_data="set:focuscat"))
    return kb

@dp.message_handler(commands=['settings'])
async def cmd_settings(message: types.Message):
    async with aiosqlite.connect(DB_PATH) as db:
        st = await get_settings(db, message.from_user.id)
    await message.answer("Настройки:", reply_markup=settings_kb(st, is_in_drip(message.from_user.id)))

@dp.callback_query_handler(lambda c: c.data and c.data.startswith("set:"))
async def cb_settings(c: types.CallbackQuery):
    _, kind, action = c.data.split(":")
    if kind == "auto":
        async with aiosqlite.connect(DB_PATH) as db:
            st = await get_settings(db, c.from_user.id)
            await set_settings(db, c.from_user.id, auto_daily=(0 if st[1]==1 else 1))
        await ensure_schedules(c.from_user.id)
        await c.answer("Переключила.")
    elif kind == "evening":
        async with aiosqlite.connect(DB_PATH) as db:
            st = await get_settings(db, c.from_user.id)
            await set_settings(db, c.from_user.id, evening_on=(0 if st[7]==1 else 1))
        await ensure_schedules(c.from_user.id)
        await c.answer("Переключила.")
    elif kind == "extra":
        async with aiosqlite.connect(DB_PATH) as db:
            st = await get_settings(db, c.from_user.id)
            await set_settings(db, c.from_user.id, extra_pre_rem=(0 if st[5]==1 else 1))
        await c.answer("Переключила.")
    elif kind == "drip":
        if c.from_user.id in DRIP_MODE: DRIP_MODE.discard(c.from_user.id)
        else: DRIP_MODE.add(c.from_user.id)
        await c.answer("Переключила.")
    elif kind == "focuscat":
        cats = await list_categories(c.from_user.id)
        kb = InlineKeyboardMarkup()
        for name, emoji in cats[:10]:
            kb.add(InlineKeyboardButton(f"{emoji} {name}", callback_data=f"focuscat:{name}"))
        kb.add(InlineKeyboardButton("❌ Сбросить", callback_data="focuscat:off"))
        return await c.message.edit_text("Выбери фокус-категорию для /plan:", reply_markup=kb)
    # refresh
    async with aiosqlite.connect(DB_PATH) as db:
        st = await get_settings(db, c.from_user.id)
    await c.message.edit_reply_markup(settings_kb(st, is_in_drip(c.from_user.id)))

@dp.callback_query_handler(lambda c: c.data and c.data.startswith("focuscat:"))
async def cb_focuscat(c: types.CallbackQuery):
    val = c.data.split(":",1)[1]
    async with aiosqlite.connect(DB_PATH) as db:
        await set_settings(db, c.from_user.id, focus_cat=(None if val=="off" else val))
    await c.message.edit_text("✅ Фокус-категория обновлена. /plan будет давать задачи оттуда по возможности.")

# Help
HELP_TEXT = """
<b>QuestBuddy — Hogwarts Edition</b>

<b>Категории</b>
• Дефолт: Работа 💼, Семья 👨‍👩‍👧, Дом 🏠, Хобби 🎨, Здоровье ❤️, Прочее ✨
• Ввод: #дом или [Дом] в тексте задачи. В /new — кнопками.
• /cats — список категорий
• /cat_add Имя [эмодзи] — добавить свою
• /cat_del Имя — удалить
• /setcat ID Имя — сменить категорию у задачи
• /todo [Имя] — отфильтровать список
• /focuscat Имя|off — фокус-категория для /plan

<b>Остальное</b>
• /help — справка, /menu — кнопки, /settings — настройки
• /daily_on, /set_daily HH:MM — утренний план (МСК)
• /new → приоритет → дедлайн → категория; пресеты есть
• /plan — ближайший квест (с учётом фокус-категории)
• /todo — список; /done ID, /skip ID
• /inbox_on — любой текст = задача (эмодзи-приоритеты ❤️🧡💛🤍, категории #тег или [Имя])
• /panic — щит на 3 мин, /dungeon10 [категория], /focus [мин], /random, /riddle
• /cup — очки факультету; /shop, /buy, /bag, /use
• /evening_on, /set_evening HH:MM — совёнок-ревью
• /export_csv /export_db /export_ics — экспорт
• /ally_code /ally_join /ally_list /ally_ping — союзники
"""

@dp.message_handler(commands=['help'])
async def cmd_help(message: types.Message):
    await message.answer(HELP_TEXT)

# --- Inbox & category parsing ---
def map_emoji_prio(txt):
    if "❤️" in txt: return 3
    if "🧡" in txt: return 2
    if "💛" in txt: return 1
    if "🤍" in txt: return 0
    return 1

@dp.message_handler(commands=['inbox_on'])
async def cmd_inbox_on(message: types.Message):
    INBOX_MODE.add(message.from_user.id)
    await ensure_default_categories(message.from_user.id)
    await message.answer("📥 Inbox-режим включён. Используй ❤️🧡💛🤍 и #категория или [Категория]. /inbox_off чтобы выйти.")

@dp.message_handler(commands=['inbox_off'])
async def cmd_inbox_off(message: types.Message):
    INBOX_MODE.discard(message.from_user.id)
    await message.answer("📥 Inbox-режим выключен.")

@dp.message_handler(lambda m: m.from_user.id in INBOX_MODE, content_types=types.ContentTypes.TEXT)
async def inbox_add(message: types.Message):
    cats = await list_categories(message.from_user.id)
    pr = map_emoji_prio(message.text)
    cat = detect_category_from_text(message.from_user.id, message.text, cats)
    text = message.text
    text = re.sub(r"[❤️🧡💛🤍]","", text)
    text = re.sub(r"#\w+","", text)
    text = re.sub(r"\[[^\]]+\]","", text).strip(" -—")
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT INTO tasks(user_id, text, created_ts, due_ts, status, priority, category) VALUES (?,?,?,?,?,?,?)",
                         (message.from_user.id, text, int(now_utc().timestamp()), None, "pending", pr, cat))
        await db.commit()
    await message.answer(f"➕ [{cat}] {text} (prio {pr}).")

# --- New task dialog with category ---
@dp.message_handler(commands=['new'])
async def cmd_new(message: types.Message):
    NEW_TASK_STATE[message.from_user.id] = {"stage": 1}
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("Сегодня 14:00", callback_data="preset:today:14-00"))
    kb.add(InlineKeyboardButton("Завтра утро (09:30)", callback_data="preset:tomorrow:09-30"))
    kb.add(InlineKeyboardButton("Через 25 мин", callback_data="preset:in:25"))
    await message.answer("✍️ Напиши текст задачи (одно сообщение) или выбери пресет ниже:", reply_markup=kb)

@dp.callback_query_handler(lambda c: c.data and c.data.startswith("preset:"))
async def cb_preset(c: types.CallbackQuery):
    data = c.data.split(":"); mode = data[1]
    if mode == "today":
        hh, mm = map(int, data[2].split("-"))
        base = to_local(now_utc()); local_dt = base.replace(hour=hh, minute=mm, second=0, microsecond=0)
        due_ts = int(local_dt.astimezone(pytz.utc).timestamp()); txt = "Задача (сегодня)"
    elif mode == "tomorrow":
        hh, mm = map(int, data[2].split("-"))
        base = to_local(now_utc()) + timedelta(days=1); local_dt = base.replace(hour=hh, minute=mm, second=0, microsecond=0)
        due_ts = int(local_dt.astimezone(pytz.utc).timestamp()); txt = "Задача (завтра утро)"
    else:
        mins = int(data[2]); due_ts = int((now_utc() + timedelta(minutes=mins)).timestamp()); txt = f"Задача (через {mins} мин)"
    cats = await list_categories(c.from_user.id); cat = cats[0][0] if cats else "Прочее"
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT INTO tasks(user_id, text, created_ts, due_ts, status, priority, category) VALUES (?,?,?,?,?,?,?)",
                         (c.from_user.id, txt, int(now_utc().timestamp()), due_ts, "pending", 2, cat))
        await db.commit()
        cur = await db.execute("SELECT last_insert_rowid()"); tid = (await cur.fetchone())[0]
    schedule_task_jobs(c.from_user.id, tid, due_ts)
    await c.message.answer(f"✅ [{cat}] квест добавлен по пресету. /plan")

@dp.message_handler(lambda m: m.from_user.id in NEW_TASK_STATE and NEW_TASK_STATE[m.from_user.id].get("stage")==1, content_types=types.ContentTypes.TEXT)
async def new_stage1(message: types.Message):
    s = NEW_TASK_STATE[message.from_user.id]; s["text"] = message.text.strip(); s["stage"]=2
    kb = InlineKeyboardMarkup()
    for i in [1,2,3]: kb.add(InlineKeyboardButton(f"Приоритет {i}", callback_data=f"new_prio:{i}"))
    await message.answer("Выбери приоритет:", reply_markup=kb)

@dp.callback_query_handler(lambda c: c.data and c.data.startswith("new_prio:"))
async def new_stage2(c: types.CallbackQuery):
    if c.from_user.id not in NEW_TASK_STATE: return await c.answer("Нет активной задачи", show_alert=True)
    pr = int(c.data.split(":")[1]); NEW_TASK_STATE[c.from_user.id]["prio"]=pr; NEW_TASK_STATE[c.from_user.id]["stage"]=3
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("Сегодня (ввести время)", callback_data="new_dead:today"))
    kb.add(InlineKeyboardButton("Завтра (ввести время)", callback_data="new_dead:tomorrow"))
    kb.add(InlineKeyboardButton("Без дедлайна", callback_data="new_dead:none"))
    await c.message.answer("Когда дедлайн?", reply_markup=kb)

@dp.callback_query_handler(lambda c: c.data and c.data.startswith("new_dead:"))
async def new_stage3(c: types.CallbackQuery):
    choice = c.data.split(":")[1]; s = NEW_TASK_STATE.get(c.from_user.id)
    if not s: return await c.answer("Нет активной задачи", show_alert=True)
    s["when_choice"] = choice
    if choice == "none":
        s["due_ts"]=None; return await ask_category(c.from_user.id, c.message)
    await c.message.answer("Введи время в формате ЧЧ:ММ (по МСК):")

@dp.message_handler(lambda m: m.from_user.id in NEW_TASK_STATE and NEW_TASK_STATE[m.from_user.id].get("stage")==3, content_types=types.ContentTypes.TEXT)
async def new_stage3_time(message: types.Message):
    s = NEW_TASK_STATE[message.from_user.id]; t = message.text.strip()
    m = re.match(r"^(\d{1,2}):(\d{2})$", t)
    if not m: return await message.reply("Формат: ЧЧ:ММ, например 14:30")
    hh, mi = int(m.group(1)), int(m.group(2))
    if not (0<=hh<=23 and 0<=mi<=59): return await message.reply("Часы 0–23, минуты 0–59.")
    base = to_local(now_utc()).replace(second=0, microsecond=0); day = base.date()
    if s.get("when_choice")=="tomorrow": day = (base + timedelta(days=1)).date()
    local_dt = LOCAL_TZ.localize(datetime.combine(day, datetime.min.time())).replace(hour=hh, minute=mi)
    s["due_ts"] = int(local_dt.astimezone(pytz.utc).timestamp())
    await ask_category(message.from_user.id, message)

async def ask_category(user_id:int, message_obj):
    cats = await list_categories(user_id)
    kb = InlineKeyboardMarkup()
    for name, emoji in cats[:8]:
        kb.add(InlineKeyboardButton(f"{emoji} {name}", callback_data=f"new_cat:{name}"))
    kb.add(InlineKeyboardButton("✍️ Другая…", callback_data="new_cat:__custom__"))
    NEW_TASK_STATE[user_id]["stage"]=4
    await message_obj.answer("Выбери категорию:", reply_markup=kb)

@dp.callback_query_handler(lambda c: c.data and c.data.startswith("new_cat:"))
async def new_stage4(c: types.CallbackQuery):
    val = c.data.split(":",1)[1]
    if val == "__custom__":
        NEW_TASK_STATE[c.from_user.id]["stage"]=5
        return await c.message.answer("Введи имя категории (до 20 символов):")
    NEW_TASK_STATE[c.from_user.id]["cat"]=val
    await finalize_new_task(c.from_user.id, c.message)

@dp.message_handler(lambda m: m.from_user.id in NEW_TASK_STATE and NEW_TASK_STATE[m.from_user.id].get("stage")==5, content_types=types.ContentTypes.TEXT)
async def new_stage5_custom(message: types.Message):
    name = message.text.strip()[:20]
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT INTO user_categories(user_id, name, emoji) VALUES (?,?,?)", (message.from_user.id, name, "✨"))
        await db.commit()
    NEW_TASK_STATE[message.from_user.id]["cat"]=name
    await finalize_new_task(message.from_user.id, message)

async def finalize_new_task(user_id:int, msg):
    s = NEW_TASK_STATE.get(user_id, {})
    text = s.get("text","[без текста]"); pr = int(s.get("prio",1)); due_ts = s.get("due_ts"); cat = s.get("cat","Прочее")
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT INTO tasks(user_id, text, created_ts, due_ts, status, priority, category) VALUES (?,?,?,?,?,?,?)",
                         (user_id, text, int(now_utc().timestamp()), due_ts, "pending", pr, cat))
        await db.commit()
        cur = await db.execute("SELECT last_insert_rowid()"); tid = (await cur.fetchone())[0]
    if due_ts: schedule_task_jobs(user_id, tid, due_ts)
    NEW_TASK_STATE.pop(user_id, None)
    await msg.answer(f"✅ [{cat}] Квест добавлен. /plan")

# --- Edit category ---
@dp.message_handler(commands=['setcat'])
async def cmd_setcat(message: types.Message):
    args = (message.get_args() or "").strip()
    m = re.match(r"^(\d+)\s+(.+)$", args)
    if not m: return await message.reply("Формат: /setcat <id> <категория>")
    tid = int(m.group(1)); cat = m.group(2).strip()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE tasks SET category=? WHERE id=? AND user_id=?", (cat, tid, message.from_user.id))
        await db.commit()
    await message.answer(f"🔖 Обновила категорию задачи #{tid} → [{cat}].")

# --- Categories list/add/del ---
@dp.message_handler(commands=['cats'])
async def cmd_cats(message: types.Message):
    cats = await list_categories(message.from_user.id)
    lines = [f"{emoji} {name}" for name, emoji in cats]
    await message.answer("📚 Категории:\n" + "\n".join(lines) + "\nДобавить: /cat_add Имя [эмодзи]\nУдалить: /cat_del Имя")

@dp.message_handler(commands=['cat_add'])
async def cmd_cat_add(message: types.Message):
    args = (message.get_args() or "").strip()
    if not args: return await message.reply("Формат: /cat_add Имя [эмодзи]")
    parts = args.split()
    if len(parts)>=2 and len(parts[-1])<=3 and parts[-1] not in ("[","]"):  # грубая эвристика эмодзи
        emoji = parts[-1]; name = " ".join(parts[:-1])
    else:
        emoji = "✨"; name = args
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT INTO user_categories(user_id, name, emoji) VALUES (?,?,?)", (message.from_user.id, name[:20], emoji))
        await db.commit()
    await message.answer(f"✅ Добавлена категория: {emoji} {name[:20]}")

@dp.message_handler(commands=['cat_del'])
async def cmd_cat_del(message: types.Message):
    name = (message.get_args() or "").strip()
    if not name: return await message.reply("Формат: /cat_del Имя")
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM user_categories WHERE user_id=? AND name=?", (message.from_user.id, name))
        await db.commit()
    await message.answer(f"🗑️ Удалила категорию: {name}")

# --- Plan/Todo with category ---
async def send_plan(user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        st = await get_settings(db, user_id)
        focus = st[10]
        if focus:
            cur = await db.execute("SELECT id, text, due_ts, priority, category FROM tasks WHERE user_id=? AND status='pending' AND category=? ORDER BY COALESCE(due_ts, 1e18), priority DESC, id ASC LIMIT 1", (user_id, focus))
            row = await cur.fetchone()
            if not row:
                cur = await db.execute("SELECT id, text, due_ts, priority, category FROM tasks WHERE user_id=? AND status='pending' ORDER BY COALESCE(due_ts, 1e18), priority DESC, id ASC LIMIT 1", (user_id,))
                row = await cur.fetchone()
        else:
            order = "priority DESC" if user_id in DRIP_MODE else "id ASC"
            cur = await db.execute(f"SELECT id, text, due_ts, priority, category FROM tasks WHERE user_id=? AND status='pending' ORDER BY COALESCE(due_ts, 1e18), {order} LIMIT 1", (user_id,))
            row = await cur.fetchone()
        if not row:
            await bot.send_message(user_id, "🎉 На сегодня квестов нет. /new или /todo.")
            return
        task_id, text, due_ts, pr, cat = row
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("✅ Готово", callback_data=f"done:{task_id}"))
    kb.add(InlineKeyboardButton("↘️ Отложить 10 мин", callback_data=f"delay10:{task_id}"))
    kb.add(InlineKeyboardButton("💣 Снести", callback_data=f"skip:{task_id}"))
    due_str = ""
    if due_ts:
        dt = to_local(datetime.fromtimestamp(due_ts, pytz.utc)).strftime("%Y-%m-%d %H:%M MSK")
        due_str = f"\n⏰ Дедлайн: <b>{dt}</b>"
    priority = "!"*pr if pr>0 else "-"
    await bot.send_message(user_id, f"🗡️ <b>Квест</b>: [{cat}] {text}\nПриоритет: {priority}{due_str}", reply_markup=kb)

@dp.message_handler(commands=['todo'])
async def cmd_todo(message: types.Message):
    arg = (message.get_args() or "").strip()
    q = ""; params=(message.from_user.id,)
    if arg:
        q = " AND LOWER(REPLACE(category,' ',''))=?"; params=(message.from_user.id, normalize_cat(arg))
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(f"SELECT id, text, due_ts, priority, category FROM tasks WHERE user_id=? AND status='pending'{q} ORDER BY COALESCE(due_ts, 1e18), priority DESC, id ASC LIMIT 100", params)
        rows = await cur.fetchall()
    if not rows: return await message.answer("Пусто. /new чтобы добавить ✨")
    lines = []
    for (tid, t, due_ts, pr, cat) in rows:
        due = ""
        if due_ts: due = " ⏰" + to_local(datetime.fromtimestamp(due_ts, pytz.utc)).strftime('%m-%d %H:%M')
        p = "!"*pr if pr else ""
        lines.append(f"<code>{tid:04d}</code> — [{cat}] {t}{due} {p}")
    await message.answer("📜 <b>Невыполненные:</b>\n" + "\n".join(lines))

# --- Finish/Skip with done_ts and house points ---
async def finish_task(user_id: int, task_id: int, done: bool):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT text, status, priority, due_ts, category FROM tasks WHERE id=? AND user_id=?", (task_id, user_id))
        row = await cur.fetchone()
        if not row: return "Не нашла такой квест."
        text, status, pr, due_ts, cat = row
        if status != "pending": return "Этот квест уже закрыт."
        if done:
            base = 12; pr_bonus = pr*6; deadline_bonus = 6 if (due_ts and now_utc().timestamp() <= due_ts) else 0
            xp = base + pr_bonus + deadline_bonus
            gold = random.randint(1,5) + pr
            hpts = 3 + pr
            async with aiosqlite.connect(DB_PATH) as db2:
                cur = await db2.execute("SELECT payload FROM events WHERE user_id=? AND date=? AND kind='house_bonus'", (user_id, to_local(now_utc()).date().isoformat()))
                rowb = await cur.fetchone()
                if rowb:
                    data = json.loads(rowb[0])
                    if data.get("type")=="double_house" and now_utc().timestamp() < data.get("until_ts",0):
                        hpts *= 2
            await db.execute("UPDATE tasks SET status='done', done_ts=? WHERE id=?", (int(now_utc().timestamp()), task_id))
            today_local = to_local(now_utc()).date().isoformat()
            cur2 = await db.execute("SELECT xp, gold, hp, streak, last_done_date FROM users WHERE user_id=?", (user_id,))
            u = await cur2.fetchone()
            prev_date = u[4]; new_streak = u[3]
            if prev_date == today_local: pass
            else:
                if prev_date is None: new_streak = 1
                else:
                    try:
                        prev = datetime.fromisoformat(prev_date).date()
                        gap = (to_local(now_utc()).date() - prev).days
                        if gap == 1: new_streak = u[3] + 1
                        else:
                            st = await get_settings(db, user_id); shield = st[6]
                            if shield > 0:
                                new_streak = u[3] + 1; await set_settings(db, user_id, streak_shield=shield-1)
                            else: new_streak = 1
                    except: new_streak = 1
            await db.execute("UPDATE users SET xp=xp+?, gold=gold+?, last_done_date=?, streak=?, house_points=house_points+? WHERE user_id=?",
                             (xp, gold, today_local, new_streak, hpts, user_id))
            await db.commit()
            house_line = f"\n🏷 Категория: [{cat}] — зачтена."
            return f"✨ Квест <b>{text}</b> выполнен! +{xp} XP, +{gold} золота.{house_line}\n🏆 Факультет получает +{hpts} очков!"
        else:
            await db.execute("UPDATE tasks SET status='skipped' WHERE id=?", (task_id,))
            await db.execute("UPDATE users SET hp = MAX(0, hp-5) WHERE user_id=?", (user_id,))
            await db.commit()
            return f"💣 Квест <b>{text}</b> снят. -5 HP. Ничего, попробуем другой. "

@dp.message_handler(commands=['done'])
async def cmd_done(message: types.Message):
    args = message.get_args().strip()
    if not args or not args.isdigit(): return await message.reply("Формат: /done <id> (смотри /todo)")
    resp = await finish_task(message.from_user.id, int(args), True); await message.answer(resp)

@dp.message_handler(commands=['skip'])
async def cmd_skip(message: types.Message):
    args = message.get_args().strip()
    if not args or not args.isdigit(): return await message.reply("Формат: /skip <id>")
    resp = await finish_task(message.from_user.id, int(args), False); await message.answer(resp)

@dp.callback_query_handler(lambda c: c.data and c.data.startswith("done:"))
async def cb_done(c: types.CallbackQuery):
    tid = int(c.data.split(":")[1]); resp = await finish_task(c.from_user.id, tid, True)
    await c.message.edit_reply_markup(); await c.message.answer(resp)

@dp.callback_query_handler(lambda c: c.data and c.data.startswith("delay10:"))
async def cb_delay(c: types.CallbackQuery):
    tid = int(c.data.split(":")[1])
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT due_ts FROM tasks WHERE id=? AND user_id=?", (tid, c.from_user.id))
        row = await cur.fetchone()
        if not row: return await c.answer("Не нашла квест", show_alert=True)
        due_ts = row[0]; new_due = int((now_utc() + timedelta(minutes=10)).timestamp()) if not due_ts else (due_ts + 600)
        await db.execute("UPDATE tasks SET due_ts=? WHERE id=?", (new_due, tid)); await db.commit()
    await c.answer("Отложено на 10 минут"); await c.message.edit_text(c.message.text + "\n↘️ Отложено на 10 минут")

@dp.callback_query_handler(lambda c: c.data and c.data.startswith("skip:"))
async def cb_skip(c: types.CallbackQuery):
    tid = int(c.data.split(":")[1]); resp = await finish_task(c.from_user.id, tid, False)
    await c.message.edit_reply_markup(); await c.message.answer(resp)

# --- Focus/panic/dungeon/stats ---
@dp.message_handler(commands=['focus'])
async def cmd_focus(message: types.Message):
    args = message.get_args().strip(); mins = 25
    if args.isdigit(): mins = max(1, min(90, int(args)))
    await message.answer(f"⏱️ Фокус-сессия {mins} минут началась. Один шаг, тихий режим.")
    run_at = to_local(now_utc()) + timedelta(minutes=mins)
    scheduler.add_job(lambda: bot.send_message(message.from_user.id, "⏰ Время! 5-мин перерыв? /focus 25 чтобы продолжить."),
                      trigger=DateTrigger(run_date=run_at), name=f"focus:{message.from_user.id}:{mins}")

@dp.message_handler(commands=['panic'])
async def cmd_panic(message: types.Message):
    async with aiosqlite.connect(DB_PATH) as db:
        st = await get_settings(db, message.from_user.id); focus = st[10]
        if focus:
            cur = await db.execute("SELECT id, text FROM tasks WHERE user_id=? AND status='pending' AND category=? ORDER BY COALESCE(due_ts, 1e18), priority DESC, id ASC LIMIT 1", (message.from_user.id, focus))
        else:
            cur = await db.execute("SELECT id, text FROM tasks WHERE user_id=? AND status='pending' ORDER BY COALESCE(due_ts, 1e18), priority DESC, id ASC LIMIT 1", (message.from_user.id,))
        row = await cur.fetchone()
    if row: tid, text = row
    else:
        text = "Дыхание 90 сек и стакан воды"
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("INSERT INTO tasks(user_id, text, created_ts, due_ts, status, priority, category) VALUES (?,?,?,?,?,?,?)",
                             (message.from_user.id, text, int(now_utc().timestamp()), None, "pending", 1, "Здоровье"))
            await db.commit()
    await message.answer(f"🛡️ ПИЗДЕЦ-ЩИТ: <b>{text}</b>\nТаймер 3 минуты — только это.")
    run_at = to_local(now_utc()) + timedelta(minutes=3)
    scheduler.add_job(lambda: bot.send_message(message.from_user.id, "⏰ 3 минуты прошло! Хочешь ещё 2? /panic"),
                      trigger=DateTrigger(run_date=run_at), name=f"panic:{message.from_user.id}")

@dp.message_handler(commands=['dungeon10'])
async def cmd_dungeon10(message: types.Message):
    cat = (message.get_args() or "").strip() or "Прочее"
    kb = InlineKeyboardMarkup()
    for i in range(1,4): kb.add(InlineKeyboardButton(f"☐ [{cat}] Чекпоинт {i}", callback_data=f"dng:{cat}:{i}:0"))
    await message.answer(f"🕳️ Данж на 10 минут — категория [{cat}]. Поехали!", reply_markup=kb)
    run_at = to_local(now_utc()) + timedelta(minutes=10)
    scheduler.add_job(lambda: bot.send_message(message.from_user.id, "🏁 Данж завершён! Проверь галки."),
                      trigger=DateTrigger(run_date=run_at), name=f"dng:{message.from_user.id}")

@dp.callback_query_handler(lambda c: c.data and c.data.startswith("dng:"))
async def cb_dungeon(c: types.CallbackQuery):
    _, cat, idx, val = c.data.split(":"); idx = int(idx); val = int(val)
    lines = [f"☐ [{cat}] Чекпоинт 1", f"☐ [{cat}] Чекпоинт 2", f"☐ [{cat}] Чекпоинт 3"]
    lines[idx-1] = ("☑" if val==0 else "☐") + lines[idx-1][1:]
    kb = InlineKeyboardMarkup()
    for i, line in enumerate(lines, start=1):
        cur = 1 if line.startswith("☑") else 0
        kb.add(InlineKeyboardButton(line, callback_data=f"dng:{cat}:{i}:{1-cur}"))
    await c.message.edit_reply_markup(kb); await c.answer("Окей")
    if all(l.startswith("☑") for l in lines):
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("UPDATE users SET xp=xp+15, gold=gold+5, house_points=house_points+5 WHERE user_id=?", (c.from_user.id,))
            await db.commit()
        await c.message.answer(f"✨ Данж [{cat}] пройден! +15 XP, +5 золота, +5 очков факультету.")

# --- Evening review, collect lists (simplified from v6) ---
async def evening_review(user_id: int):
    await bot.send_message(user_id, "🦉 Вечерний совёнок:\n1) Что сегодня удалось? (одно сообщение)")
    COLLECT_STATE[user_id] = {'mode': 'evening_q1'}

@dp.message_handler(lambda m: COLLECT_STATE.get(m.from_user.id,{}).get('mode')=='evening_q1', content_types=types.ContentTypes.TEXT)
async def evening_q1(message: types.Message):
    COLLECT_STATE[message.from_user.id] = {'mode': 'evening_q2'}
    await message.answer("2) Что переносим на завтра? Напиши через запятую (можно пусто).")

@dp.message_handler(lambda m: COLLECT_STATE.get(m.from_user.id,{}).get('mode')=='evening_q2', content_types=types.ContentTypes.TEXT)
async def evening_q2(message: types.Message):
    carry = [p.strip() for p in message.text.split(",") if p.strip()]
    async with aiosqlite.connect(DB_PATH) as db:
        for t in carry:
            await db.execute("INSERT INTO tasks(user_id, text, created_ts, due_ts, status, priority, category) VALUES (?,?,?,?,?,?,?)",
                             (message.from_user.id, t, int(now_utc().timestamp()), None, "pending", 2, "Работа"))
        await db.commit()
    COLLECT_STATE[message.from_user.id] = {'mode': 'evening_q3'}
    await message.answer("3) Один маленький шаг на утро (текст задачи):")

@dp.message_handler(lambda m: COLLECT_STATE.get(m.from_user.id,{}).get('mode')=='evening_q3', content_types=types.ContentTypes.TEXT)
async def evening_q3(message: types.Message):
    base = to_local(now_utc()).replace(second=0, microsecond=0) + timedelta(days=1)
    local_dt = base.replace(hour=8, minute=45); due_ts = int(local_dt.astimezone(pytz.utc).timestamp())
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT INTO tasks(user_id, text, created_ts, due_ts, status, priority, category) VALUES (?,?,?,?,?,?,?)",
                         (message.from_user.id, message.text.strip(), int(now_utc().timestamp()), due_ts, "pending", 2, "Работа"))
        await db.commit(); cur = await db.execute("SELECT last_insert_rowid()"); tid = (await cur.fetchone())[0]
    schedule_task_jobs(message.from_user.id, tid, due_ts); COLLECT_STATE.pop(message.from_user.id, None)
    await message.answer("✅ План на завтра создан. Спокойной ночи!")

# --- Collect morning lists with categories ---
@dp.message_handler(lambda m: COLLECT_STATE.get(m.from_user.id,{}).get('mode')=='work_list', content_types=types.ContentTypes.TEXT)
async def collect_work_list(message: types.Message):
    COLLECT_STATE.pop(message.from_user.id, None)
    cats = await list_categories(message.from_user.id)
    parts = [p.strip() for p in message.text.split(",") if p.strip()]; created=0
    async with aiosqlite.connect(DB_PATH) as db:
        for p in parts:
            pr = map_emoji_prio(p); cat = detect_category_from_text(message.from_user.id, p, cats)
            clean = re.sub(r"[❤️🧡💛🤍]","", p); clean = re.sub(r"#\w+","", clean); clean = re.sub(r"\[[^\]]+\]","", clean).strip(" -—")
            await db.execute("INSERT INTO tasks(user_id, text, created_ts, due_ts, status, priority, category) VALUES (?,?,?,?,?,?,?)",
                             (message.from_user.id, clean, int(now_utc().timestamp()), None, "pending", pr, cat)); created+=1
        await db.commit()
    await message.answer(f"✅ Добавлено задач: {created}.\nТеперь скинь задачи <b>ко времени</b> через запятую: <i>Название @ ЧЧ:ММ [Категория|#тег]</i>", reply_markup=ForceReply(selective=True))
    COLLECT_STATE[message.from_user.id] = {'mode': 'timed_list'}

@dp.message_handler(lambda m: COLLECT_STATE.get(m.from_user.id,{}).get('mode')=='timed_list', content_types=types.ContentTypes.TEXT)
async def collect_timed_list(message: types.Message):
    COLLECT_STATE.pop(message.from_user.id, None)
    cats = await list_categories(message.from_user.id)
    parts = [p.strip() for p in message.text.split(",") if p.strip()]; created=0
    for p in parts:
        m = re.search(r"@\s*(\d{1,2}):(\d{2})", p)
        if not m: continue
        hh, mi = int(m.group(1)), int(m.group(2))
        cat = detect_category_from_text(message.from_user.id, p, cats)
        text = re.sub(r"@\s*\d{1,2}:\d{2}", "", p); text = re.sub(r"#\w+","", text); text = re.sub(r"\[[^\]]+\]","", text)
        base = to_local(now_utc()).replace(second=0, microsecond=0); local_dt = base.replace(hour=hh, minute=mi, second=0, microsecond=0)
        due_ts = int(local_dt.astimezone(pytz.utc).timestamp())
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("INSERT INTO tasks(user_id, text, created_ts, due_ts, status, priority, category) VALUES (?,?,?,?,?,?,?)",
                             (message.from_user.id, text.strip(" -—"), int(now_utc().timestamp()), due_ts, "pending", 2, cat))
            await db.commit(); cur = await db.execute("SELECT last_insert_rowid()"); tid = (await cur.fetchone())[0]
        schedule_task_jobs(message.from_user.id, tid, due_ts); created+=1
    await message.answer(f"🗓️ Добавлено задач ко времени: {created}. Напомню за 30 мин (и за 10 мин, если включена Сова). /plan")

# --- Allies (from v6), Cup, Shop, Exports, etc. (shortened where possible) ---
SHOP = [("focus15","Эликсир Фокуса (15 мин)",15,"Запускает 15-мин блиц."), ("owl","Сова-напоминалка",20,"Доп. -10 мин пинг."), ("streak","Амулет Стрика",30,"Защитит стрик один раз."), ("scarf","Шарф Гриффиндора",10,"Косметика.")]

async def add_item(user_id: int, code: str, qty: int=1):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT id, qty FROM inventory WHERE user_id=? AND code=?", (user_id, code)); row = await cur.fetchone()
        if row: await db.execute("UPDATE inventory SET qty=? WHERE id=?", (row[1]+qty, row[0]))
        else: await db.execute("INSERT INTO inventory(user_id, code, qty) VALUES (?,?,?)", (user_id, code, qty))
        await db.commit()

@dp.message_handler(commands=['shop'])
async def cmd_shop(message: types.Message):
    lines = [f"• <b>{n}</b> — {p} зол.\n  {d}\n  Купить: <code>/buy {c}</code>" for c,n,p,d in SHOP]
    await message.answer("🛒 <b>Магазин</b>\n" + "\n".join(lines))

@dp.message_handler(commands=['buy'])
async def cmd_buy(message: types.Message):
    code = (message.get_args() or "").strip(); item = next((it for it in SHOP if it[0]==code), None)
    if not item: return await message.reply("Формат: /buy focus15|owl|streak|scarf")
    _, name, price, _ = item
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT gold FROM users WHERE user_id=?", (message.from_user.id,)); gold = (await cur.fetchone())[0]
        if gold < price: return await message.reply(f"Нужно {price}, у тебя {gold}.")
        await db.execute("UPDATE users SET gold=? WHERE user_id=?", (gold-price, message.from_user.id)); await db.commit()
    await add_item(message.from_user.id, code, 1)
    if code=="owl":
        async with aiosqlite.connect(DB_PATH) as db: await set_settings(db, message.from_user.id, extra_pre_rem=1)
    await message.answer(f"✅ Куплено: {name}. /bag")

@dp.message_handler(commands=['bag'])
async def cmd_bag(message: types.Message):
    async with aiosqlite.connect(DB_PATH) as db: cur = await db.execute("SELECT code, qty FROM inventory WHERE user_id=?", (message.from_user.id,)); rows = await cur.fetchall()
    if not rows: return await message.answer("🎒 Инвентарь пуст.")
    await message.answer("🎒 Инвентарь:\n" + "\n".join(f"{c} ×{q}" for c,q in rows) + "\n/use <код>")

@dp.message_handler(commands=['use'])
async def cmd_use(message: types.Message):
    code = (message.get_args() or "").strip()
    if code not in ["focus15","streak","scarf","owl"]: return await message.reply("Использование: /use focus15|streak|scarf|owl")
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT id, qty FROM inventory WHERE user_id=? AND code=?", (message.from_user.id, code)); row = await cur.fetchone()
        if not row or row[1]<=0: return await message.reply("Нет такого предмета.")
        if code in ("focus15","streak"): await db.execute("UPDATE inventory SET qty=? WHERE id=?", (row[1]-1, row[0])); await db.commit()
    if code=="focus15":
        await message.answer("⏱️ Блиц-фокус 15 минут.")
        run_at = to_local(now_utc()) + timedelta(minutes=15)
        scheduler.add_job(lambda: bot.send_message(message.from_user.id, "⏰ 15 минут прошло!"), trigger=DateTrigger(run_date=run_at), name=f"focus15:{message.from_user.id}")
    elif code=="streak":
        async with aiosqlite.connect(DB_PATH) as db: st = await get_settings(db, message.from_user.id); await set_settings(db, message.from_user.id, streak_shield=st[6]+1)
        await message.answer("🛡️ Амулет Стрика активирован.")
    elif code=="scarf": await message.answer("🧣 Шарф Гриффиндора надет.")
    elif code=="owl":
        async with aiosqlite.connect(DB_PATH) as db: await set_settings(db, message.from_user.id, extra_pre_rem=1)
    await message.answer("Готово.")

# Cup & Allies
@dp.message_handler(commands=['cup'])
async def cmd_cup(message: types.Message):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT house, house_points FROM users WHERE user_id=?", (message.from_user.id,)); house, pts = (await cur.fetchone())
        cur2 = await db.execute("SELECT kind, payload FROM events WHERE user_id=? AND date=?", (message.from_user.id, to_local(now_utc()).date().isoformat())); evs = await cur2.fetchall()
    bonus = "—"
    for k,p in evs:
        if k=="house_bonus":
            data=json.loads(p)
            if data.get("type")=="double_house" and now_utc().timestamp()<data.get("until_ts",0):
                tl = to_local(datetime.fromtimestamp(data["until_ts"], pytz.utc)).strftime("%H:%M"); bonus=f"x2 до {tl}"
    await message.answer(f"🏰 Факультет: {house or 'Гриффиндор'}\n🏆 Очки: {pts}\n🎖 Бонусы сегодня: {bonus}")

@dp.message_handler(commands=['ally_code'])
async def cmd_ally_code(message: types.Message):
    code = f"{message.from_user.id}-{random.randint(1000,9999)}"; ALLY_CODES[code] = message.from_user.id
    await message.answer(f"🔑 Код: <code>{code}</code>\nДруг пишет: <code>/ally_join {code}</code>")

@dp.message_handler(commands=['ally_join'])
async def cmd_ally_join(message: types.Message):
    code = (message.get_args() or "").strip()
    if code not in ALLY_CODES: return await message.reply("Код не найден.")
    owner = ALLY_CODES.pop(code)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT OR IGNORE INTO allies(user_id, ally_id) VALUES (?,?)", (owner, message.from_user.id))
        await db.execute("INSERT OR IGNORE INTO allies(user_id, ally_id) VALUES (?,?)", (message.from_user.id, owner))
        await db.commit()
    await message.answer("🤝 Союз установлен. /ally_list")

@dp.message_handler(commands=['ally_list'])
async def cmd_ally_list(message: types.Message):
    async with aiosqlite.connect(DB_PATH) as db: cur = await db.execute("SELECT ally_id FROM allies WHERE user_id=?", (message.from_user.id,)); rows = await cur.fetchall()
    if not rows: return await message.answer("Пока союзников нет. /ally_code чтобы пригласить.")
    await message.answer("👥 Союзники (ID): " + ", ".join(str(r[0]) for r in rows))

@dp.message_handler(commands=['ally_ping'])
async def cmd_ally_ping(message: types.Message):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT ally_id FROM allies WHERE user_id=?", (message.from_user.id,)); rows = await cur.fetchall()
        cur2 = await db.execute("SELECT xp, streak FROM users WHERE user_id=?", (message.from_user.id,)); xp, streak = (await cur2.fetchone())
    if not rows: return await message.answer("Нет союзников.")
    lvl = 1 + int(math.floor((max(0, xp)/130.0)**0.8))
    for (ally_id,) in rows:
        try: await bot.send_message(ally_id, f"📣 Союзник: уровень {lvl}, XP {xp}, стрик {streak}. Поддержи эмодзи!")
        except Exception as e: logging.warning(f"ally ping fail {ally_id}: {e}")
    await message.answer("📤 Отчёт отправлен.")

# --- Stats 7 days ---
@dp.message_handler(commands=['stats'])
async def cmd_stats(message: types.Message):
    since = int((now_utc() - timedelta(days=7)).timestamp())
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("""SELECT category, COUNT(*) FROM tasks 
                                  WHERE user_id=? AND status='done' AND done_ts IS NOT NULL AND done_ts >= ?
                                  GROUP BY category ORDER BY COUNT(*) DESC""", (message.from_user.id, since))
        rows = await cur.fetchall()
    if not rows: return await message.answer("За 7 дней выполненных задач нет — начнём сегодня! /plan")
    total = sum(c for _,c in rows)
    lines = [f"[{cat}] — {cnt} ({int(cnt*100/total)}%)" for cat, cnt in rows]
    await message.answer("📈 За 7 дней по категориям:\n" + "\n".join(lines))

# --- Exports ---
@dp.message_handler(commands=['export_csv'])
async def cmd_export_csv(message: types.Message):
    import csv
    path = os.path.join(os.path.dirname(DB_PATH), f"export_{message.from_user.id}.csv")
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT id, text, created_ts, due_ts, status, priority, category, done_ts FROM tasks WHERE user_id=?", (message.from_user.id,))
        rows = await cur.fetchall()
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["id","text","created_ts","due_ts","status","priority","category","done_ts"])
        for r in rows: w.writerow(r)
    await bot.send_document(message.chat.id, types.InputFile(path), caption="CSV экспорт")

@dp.message_handler(commands=['export_db'])
async def cmd_export_db(message: types.Message):
    await bot.send_document(message.chat.id, types.InputFile(DB_PATH), caption="SQLite база (резервная копия)")

@dp.message_handler(commands=['export_ics'])
async def cmd_export_ics(message: types.Message):
    path = os.path.join(os.path.dirname(DB_PATH), f"tasks_{message.from_user.id}.ics")
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT text, due_ts, category FROM tasks WHERE user_id=? AND status='pending' AND due_ts IS NOT NULL AND due_ts > ?", (message.from_user.id, int(now_utc().timestamp())))
        rows = await cur.fetchall()
    def dtstamp(ts): return datetime.utcfromtimestamp(ts).strftime("%Y%m%dT%H%M%SZ")
    with open(path, "w", encoding="utf-8") as f:
        f.write("BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//QuestBuddy//Hogwarts//EN\n")
        for text, ts, cat in rows:
            start = dtstamp(ts)
            f.write("BEGIN:VEVENT\n")
            f.write(f"UID:{message.from_user.id}-{ts}@questbuddy\n")
            f.write(f"DTSTAMP:{start}\n")
            f.write(f"DTSTART:{start}\n")
            f.write(f"SUMMARY:[{cat}] {text}\n")
            f.write("END:VEVENT\n")
        f.write("END:VCALENDAR\n")
    await bot.send_document(message.chat.id, types.InputFile(path), caption="ICS календарь (с категориями)")

# --- Checklist callbacks ---
def checklist_kb(items):
    kb = InlineKeyboardMarkup(row_width=1)
    for iid, title, done in items:
        mark = "☑" if done else "☐"
        kb.add(InlineKeyboardButton(f"{mark} {title}", callback_data=f"chk:{iid}:{0 if done else 1}"))
    return kb

@dp.callback_query_handler(lambda c: c.data and c.data.startswith("chk:"))
async def cb_check(c: types.CallbackQuery):
    _, iid, to = c.data.split(":"); iid=int(iid); to=int(to)
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT title, done FROM daily_items WHERE id=?", (iid,)); row = await cur.fetchone()
        if not row: return await c.answer("Уже неактуально", show_alert=True)
        title, done = row
        if done != to:
            await db.execute("UPDATE daily_items SET done=? WHERE id=?", (to, iid))
            if to == 1: await db.execute("UPDATE users SET xp=xp+12, gold=gold+2, house_points=house_points+5 WHERE user_id=?", (c.from_user.id,))
            else: await db.execute("UPDATE users SET xp=MAX(0,xp-5) WHERE user_id=?", (c.from_user.id,))
        await db.commit()
        local_today = to_local(now_utc()).date().isoformat()
        cur2 = await db.execute("SELECT id, title, done FROM daily_items WHERE user_id=? AND date=? ORDER BY id", (c.from_user.id, local_today)); items = await cur2.fetchall()
    await c.message.edit_reply_markup(checklist_kb(items)); await c.answer("Готово!" if to==1 else "Сняла галку")

# --- Startup ---
async def on_startup(dp):
    await init_db()
    scheduler.configure(timezone=LOCAL_TZ)
    scheduler.start()
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT user_id FROM users"); users = [r[0] for r in await cur.fetchall()]
    for uid in users:
        try: await ensure_schedules(uid)
        except Exception as e: logging.error(f"ensure_schedules {uid}: {e}")
    logging.info("QuestBuddy v7 started.")

if __name__ == "__main__":
    asyncio.get_event_loop().run_until_complete(on_startup(dp))
    executor.start_polling(dp, skip_updates=True)
