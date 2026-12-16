import os, json, time, hmac, hashlib, sqlite3, math, asyncio
from pathlib import Path
from urllib.parse import parse_qsl
from datetime import datetime, timezone
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, WebAppInfo, MenuButtonWebApp, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.enums import ParseMode

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEBAPP_URL = os.getenv("WEBAPP_URL", "http://127.0.0.1:8000").strip()
DEV_MODE = os.getenv("DEV_MODE", "false").lower() == "true"
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
DB_PATH = os.getenv("DATABASE_PATH", str(ROOT / "cosmic_clicker.sqlite3"))
IS_RENDER = os.getenv("RENDER", "").lower() == "true" or bool(os.getenv("RENDER_SERVICE_ID"))

if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = "postgresql://" + DATABASE_URL[len("postgres://"):]
if DATABASE_URL and not DATABASE_URL.startswith("postgresql://"):
    raise RuntimeError("DATABASE_URL must be a PostgreSQL URL.")
if IS_RENDER and not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is missing on Render. Add the PostgreSQL Internal Database URL.")
USE_POSTGRES = bool(DATABASE_URL)

UPGRADES = [
    {"id":"drill","name":"Кристальный бур","icon":"⛏️","base":15,"growth":1.16,"rate":0.2,"desc":"Добывает звёздную пыль из недр ЭОН."},
    {"id":"drone","name":"Дрон-собиратель","icon":"🛸","base":100,"growth":1.17,"rate":1.5,"desc":"Автоматический сбор кристаллов."},
    {"id":"station","name":"Орбитальная станция","icon":"🛰️","base":650,"growth":1.18,"rate":9,"desc":"Промышленность на орбите планеты."},
    {"id":"reactor","name":"Ядро синтеза","icon":"⚛️","base":4500,"growth":1.19,"rate":55,"desc":"Преобразует энергию в звёздную пыль."},
    {"id":"portal","name":"Звёздный портал","icon":"🌀","base":30000,"growth":1.20,"rate":330,"desc":"Открывает канал к дальним мирам."},
    {"id":"dyson","name":"Сфера Дайсона","icon":"🌌","base":250000,"growth":1.21,"rate":2100,"desc":"Мощь целой звезды для ЭОН."},
]
ACHIEVEMENTS = [
    ("first","Первый контакт","Собери 1 звёздную пыль","✦","total",1),
    ("hundred","Начинающий шахтёр","Собери 100 звёздной пыли","⛏️","total",100),
    ("thousand","Кристальный магнат","Собери 1 000 звёздной пыли","💎","total",1000),
    ("million","Хранитель галактики","Собери 1 миллион звёздной пыли","👑","total",1000000),
    ("clicker","Сила прикосновения","Сделай 100 касаний","👆","clicks",100),
    ("builder","Первый строитель","Купи 10 модулей","🔧","bought",10),
    ("collector","Промышленная империя","Купи 50 модулей","🏭","bought",50),
    ("passive","Поток звёздной пыли","Достигни 100 пыли/сек","⚡","eps",100),
    ("tycoon","Космический магнат","Достигни 10 000 пыли/сек","🚀","eps",10000),
    ("explorer","Пробуждение ЭОН","Достигни 10 уровня","🌠","level",10),
]

def db():
    if USE_POSTGRES:
        import psycopg
        from psycopg.rows import dict_row
        return psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=10)
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    return con

def sql(q):
    return q.replace("?", "%s") if USE_POSTGRES else q

def init_db():
    if USE_POSTGRES:
        ddl = """CREATE TABLE IF NOT EXISTS players(
        user_id BIGINT PRIMARY KEY, username TEXT, first_name TEXT,
        energy DOUBLE PRECISION NOT NULL DEFAULT 0, total DOUBLE PRECISION NOT NULL DEFAULT 0,
        clicks BIGINT NOT NULL DEFAULT 0, bought BIGINT NOT NULL DEFAULT 0,
        levels TEXT NOT NULL DEFAULT '{}', achievements TEXT NOT NULL DEFAULT '[]',
        created_at DOUBLE PRECISION NOT NULL, updated_at DOUBLE PRECISION NOT NULL,
        last_seen DOUBLE PRECISION NOT NULL, daily_at TEXT)"""
    else:
        ddl = """CREATE TABLE IF NOT EXISTS players(
        user_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT,
        energy REAL NOT NULL DEFAULT 0, total REAL NOT NULL DEFAULT 0,
        clicks INTEGER NOT NULL DEFAULT 0, bought INTEGER NOT NULL DEFAULT 0,
        levels TEXT NOT NULL DEFAULT '{}', achievements TEXT NOT NULL DEFAULT '[]',
        created_at REAL NOT NULL, updated_at REAL NOT NULL, last_seen REAL NOT NULL,
        daily_at TEXT)"""
    with db() as c:
        c.execute(ddl)
        c.execute("CREATE INDEX IF NOT EXISTS players_total_idx ON players(total DESC)")
        if USE_POSTGRES:
            c.execute("ALTER TABLE players ADD COLUMN IF NOT EXISTS daily_at TEXT")
        c.execute("CREATE TABLE IF NOT EXISTS maintenance_flags(flag TEXT PRIMARY KEY, executed_at DOUBLE PRECISION NOT NULL)")
        reset = c.execute(
            sql("INSERT INTO maintenance_flags(flag, executed_at) VALUES(?, ?) ON CONFLICT(flag) DO NOTHING"),
            ("reset_all_player_progress_2026_12_16", time.time())
        )
        if reset.rowcount == 1:
            now = time.time()
            c.execute("""UPDATE players SET energy=0,total=0,clicks=0,bought=0,
                levels='{}',achievements='[]',daily_at=NULL,updated_at=?,last_seen=?""",
                (now, now))
            print("[database] One-time player progress reset completed.")
        c.execute("SELECT 1").fetchone()
    print("[database] Connected backend:", "PostgreSQL" if USE_POSTGRES else "SQLite")

def validate_init_data(raw):
    if DEV_MODE and not raw:
        return {"id":100000001,"first_name":"Командир","username":"commander"}
    if not TOKEN or not raw:
        raise HTTPException(401, "Telegram authorization required")
    try:
        pairs = dict(parse_qsl(raw, keep_blank_values=True))
        received = pairs.pop("hash")
        auth_date = int(pairs.get("auth_date","0"))
        if abs(time.time()-auth_date) > 86400:
            raise ValueError("Expired initData")
        check = "\n".join(f"{k}={v}" for k,v in sorted(pairs.items()))
        secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
        expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, received):
            raise ValueError("Invalid signature")
        return json.loads(pairs["user"])
    except Exception as e:
        raise HTTPException(401, "Invalid or expired Telegram initData") from e

def get_player(user):
    uid, now = int(user["id"]), time.time()
    with db() as c:
        row = c.execute(sql("SELECT * FROM players WHERE user_id=?"),(uid,)).fetchone()
        if row is None:
            c.execute(sql("INSERT INTO players(user_id,username,first_name,created_at,updated_at,last_seen) VALUES(?,?,?,?,?,?)"),
                      (uid,user.get("username"),user.get("first_name","Командир"),now,now,now))
            row = c.execute(sql("SELECT * FROM players WHERE user_id=?"),(uid,)).fetchone()
        else:
            c.execute(sql("UPDATE players SET username=?,first_name=?,updated_at=? WHERE user_id=?"),
                      (user.get("username"),user.get("first_name","Командир"),now,uid))
    return dict(row)

def rate(levels):
    return sum((levels.get(u["id"],0) or 0)*u["rate"] for u in UPGRADES)

def player_level(total):
    return 1 + int(math.sqrt(max(0,total)/100))

def cost(u, levels):
    level = max(0, int(levels.get(u["id"], 0) or 0))
    growth = u["growth"]
    # First 5 levels stay accessible; levels 6-15 cost more,
    # and every level after 15 enters the long-term progression.
    price = (
        u["base"]
        * (growth ** min(level, 5))
        * ((growth * 1.08) ** min(max(level - 5, 0), 10))
        * ((growth * 1.12) ** max(level - 15, 0))
    )
    return math.ceil(price)

def award(p):
    levels = json.loads(p["levels"])
    unlocked = set(json.loads(p["achievements"]))
    values = {"total":p["total"],"clicks":p["clicks"],"bought":p["bought"],
              "eps":rate(levels),"level":player_level(p["total"])}
    for aid,_,_,_,field,target in ACHIEVEMENTS:
        if values[field] >= target:
            unlocked.add(aid)
    return sorted(unlocked)

def save_state(uid, energy, total, clicks, bought, levels, achievements, daily_at=None):
    now = time.time()
    with db() as c:
        if daily_at is None:
            c.execute(sql("""UPDATE players SET energy=?,total=?,clicks=?,bought=?,levels=?,achievements=?,updated_at=?,last_seen=? WHERE user_id=?"""),
                (max(0,energy),max(0,total),clicks,bought,json.dumps(levels),json.dumps(achievements),now,now,uid))
        else:
            c.execute(sql("""UPDATE players SET energy=?,total=?,clicks=?,bought=?,levels=?,achievements=?,daily_at=?,updated_at=?,last_seen=? WHERE user_id=?"""),
                (max(0,energy),max(0,total),clicks,bought,json.dumps(levels),json.dumps(achievements),daily_at,now,now,uid))

def make_state(p, offline=0):
    levels = json.loads(p["levels"])
    unlocked = json.loads(p["achievements"])
    eps, lvl = rate(levels), player_level(p["total"])
    return {
        "energy":round(p["energy"],3),"total":round(p["total"],3),"clicks":p["clicks"],
        "bought":p["bought"],"levels":levels,"eps":round(eps,2),
        "click_power":1+int(p["bought"]/5),"level":lvl,"offline":round(offline,2),
        "achievements":unlocked,
        "upgrades":[{**u,"owned":levels.get(u["id"],0),"cost":cost(u,levels)} for u in UPGRADES],
        "achievement_catalog":[{"id":a[0],"name":a[1],"desc":a[2],"icon":a[3],"unlocked":a[0] in unlocked} for a in ACHIEVEMENTS],
        "daily_available":p["daily_at"] != datetime.now(timezone.utc).date().isoformat()
    }

def state_for(user):
    p = get_player(user)
    now = time.time()
    levels = json.loads(p["levels"])
    offline = min(86400,max(0,now-p["last_seen"]-2))*rate(levels)*0.5
    energy, total = p["energy"]+offline, p["total"]+offline
    ach = award({**p,"energy":energy,"total":total})
    save_state(p["user_id"],energy,total,p["clicks"],p["bought"],levels,ach)
    return make_state({**p,"energy":energy,"total":total,"achievements":json.dumps(ach)},offline)

class Action(BaseModel):
    action: str
    upgrade_id: str | None = None

@asynccontextmanager
async def lifespan(app):
    init_db()
    yield

app = FastAPI(title="COSMIC CLICKER API", lifespan=lifespan)
app.mount("/static",StaticFiles(directory=ROOT/"web"),name="static")

@app.get("/health")
def health():
    return {"status":"ok","database":"postgresql" if USE_POSTGRES else "sqlite"}

@app.get("/")
def index():
    return FileResponse(ROOT/"web"/"index.html")

def auth(authorization):
    raw = authorization.removeprefix("tma ").strip() if authorization else ""
    return validate_init_data(raw)

@app.get("/api/state")
def api_state(authorization: str | None=Header(default=None)):
    return state_for(auth(authorization))

@app.post("/api/action")
def api_action(body:Action, authorization: str | None=Header(default=None)):
    user = auth(authorization)
    p = get_player(user)
    levels = json.loads(p["levels"])
    now = time.time()
    offline = min(86400,max(0,now-p["last_seen"]-2))*rate(levels)*0.5
    energy, total = p["energy"]+offline, p["total"]+offline
    clicks, bought, daily = p["clicks"], p["bought"], p["daily_at"]
    if body.action == "click":
        amount = 1 + int(bought/5)
        energy += amount; total += amount; clicks += 1
    elif body.action == "buy":
        u = next((x for x in UPGRADES if x["id"] == body.upgrade_id),None)
        if not u: raise HTTPException(400,"Unknown upgrade")
        price = cost(u,levels)
        if energy < price: raise HTTPException(400,"Not enough stardust")
        energy -= price; levels[u["id"]] = levels.get(u["id"],0)+1; bought += 1
    elif body.action == "daily":
        today = datetime.now(timezone.utc).date().isoformat()
        if daily == today: raise HTTPException(400,"Daily reward already claimed")
        energy += 250; total += 250; daily = today
    else:
        raise HTTPException(400,"Unknown action")
    temp = {**p,"energy":energy,"total":total,"clicks":clicks,"bought":bought,"levels":json.dumps(levels)}
    achievements = award(temp)
    save_state(p["user_id"],energy,total,clicks,bought,levels,achievements,daily)
    return make_state(get_player(user))

@app.get("/api/leaderboard")
def leaderboard(authorization: str | None=Header(default=None)):
    auth(authorization)
    with db() as c:
        rows = c.execute(sql("SELECT first_name,username,total FROM players ORDER BY total DESC LIMIT 10")).fetchall()
    return [{"name":r["first_name"] or r["username"] or "Командир","total":int(r["total"])} for r in rows]

bot = None
dp = Dispatcher()

@dp.message(CommandStart())
async def start(message:Message):
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🌌 Открыть планету ЭОН",web_app=WebAppInfo(url=WEBAPP_URL))
    ]])
    await message.answer("🌌 <b>COSMIC CLICKER</b>\n\nКомандир, планета ЭОН ждёт пробуждения. Добывай звёздную пыль, строй станции и раскрывай тайны галактики.",reply_markup=kb,parse_mode=ParseMode.HTML)

@dp.message(Command("top"))
async def top(message:Message):
    with db() as c:
        rows = c.execute(sql("SELECT first_name,total FROM players ORDER BY total DESC LIMIT 10")).fetchall()
    body = "".join(f"{i}. {r['first_name'] or 'Командир'} — {int(r['total']):,} ✨\n" for i,r in enumerate(rows,1))
    await message.answer("🏆 <b>ТОП КОМАНДИРОВ</b>\n\n"+(body or "Рейтинг пока пуст."),parse_mode=ParseMode.HTML)

@dp.message(Command("help"))
async def help_cmd(message:Message):
    await message.answer("/start — открыть игру\n/top — рейтинг игроков\n/help — помощь")

async def main():
    if not TOKEN or TOKEN.startswith("PASTE_"):
        raise RuntimeError("Укажите BOT_TOKEN в .env")
    global bot
    bot = Bot(TOKEN)
    await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="Играть",web_app=WebAppInfo(url=WEBAPP_URL)))
    await dp.start_polling(bot)

if __name__ == "__main__":
    import threading, uvicorn
    threading.Thread(target=lambda:uvicorn.run(app,host="0.0.0.0",port=int(os.getenv("PORT",8000)),log_level="info"),daemon=True).start()
    asyncio.run(main())
