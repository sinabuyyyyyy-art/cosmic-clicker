import os, json, time, hmac, hashlib, sqlite3, math
from urllib.parse import parse_qsl
from pathlib import Path
from datetime import datetime, timezone
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, WebAppInfo, MenuButtonWebApp, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.enums import ParseMode
from contextlib import asynccontextmanager
import asyncio

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
TOKEN = os.getenv("BOT_TOKEN", "")
WEBAPP_URL = os.getenv("WEBAPP_URL", "http://127.0.0.1:8000")
DEV_MODE = os.getenv("DEV_MODE", "false").lower() == "true"
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
DB_PATH = os.getenv("DATABASE_PATH", str(ROOT / "cosmic_clicker.sqlite3"))
IS_RENDER = (os.getenv("RENDER", "").lower() == "true" or bool(os.getenv("RENDER_SERVICE_ID")))

# Normalize Render's legacy postgres:// URL and never silently use temporary
# SQLite storage on Render when the persistent database URL is missing.
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = "postgresql://" + DATABASE_URL[len("postgres://"):]
if DATABASE_URL and not DATABASE_URL.startswith("postgresql://"):
    raise RuntimeError("DATABASE_URL must be a PostgreSQL URL (postgresql://...).")
if IS_RENDER and not DATABASE_URL:
    raise RuntimeError(
        "DATABASE_URL is missing on Render. Add the PostgreSQL Internal Database URL "
        "to this Web Service's Environment before starting the game."
    )
USE_POSTGRES = bool(DATABASE_URL)

UPGRADES = [
    {"id":"drill","name":"Лазерный бур","icon":"⛏️","base":15,"growth":1.16,"rate":0.2,"desc":"Медленно, но верно добывает энергию."},
    {"id":"drone","name":"Дрон-сборщик","icon":"🛸","base":100,"growth":1.17,"rate":1.5,"desc":"Автоматизированная добыча."},
    {"id":"station","name":"Орбитальная станция","icon":"🛰️","base":650,"growth":1.18,"rate":9,"desc":"Промышленность на орбите."},
    {"id":"reactor","name":"Ядерный реактор","icon":"☢️","base":4500,"growth":1.19,"rate":55,"desc":"Мощный источник энергии."},
    {"id":"portal","name":"Звёздный портал","icon":"🌀","base":30000,"growth":1.20,"rate":330,"desc":"Энергия из другого измерения."},
    {"id":"dyson","name":"Сфера Дайсона","icon":"🌌","base":250000,"growth":1.21,"rate":2100,"desc":"Мощь целой звезды."},
]
ACHIEVEMENTS = [
    ("first","Первый контакт","Собери 1 энергии","✦","total",1),
    ("hundred","Начинающий шахтёр","Собери 100 энергии","⛏️","total",100),
    ("thousand","Энергетический магнат","Собери 1 000 энергии","💎","total",1000),
    ("million","Миллионер галактики","Собери 1 миллион энергии","👑","total",1_000_000),
    ("clicker","Сила пальца","Сделай 100 кликов","👆","clicks",100),
    ("builder","Первый конструктор","Купи 10 модулей","🔧","bought",10),
    ("collector","Индустриальная империя","Купи 50 модулей","🏭","bought",50),
    ("passive","Энергетический поток","Достигни 100 энергии/сек","⚡","eps",100),
    ("tycoon","Космический магнат","Достигни 10 000 энергии/сек","🚀","eps",10000),
    ("explorer","Покоритель космоса","Достигни 10 уровня","🌠","level",10),
]

def db():
    """Return a PostgreSQL connection when DATABASE_URL is set, otherwise SQLite."""
    if USE_POSTGRES:
        import psycopg
        from psycopg.rows import dict_row
        return psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=10)
    con=sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory=sqlite3.Row
    return con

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
            # Safe additive migration for an existing PostgreSQL table.
            c.execute("ALTER TABLE players ADD COLUMN IF NOT EXISTS daily_at TEXT")
    backend = "PostgreSQL" if USE_POSTGRES else "SQLite"
    print(f"[database] Connected backend: {backend}")
    # Verify credentials/connectivity during startup, not on the first player action.
    with db() as c:
        c.execute("SELECT 1").fetchone()

def validate_init_data(raw: str):
    if DEV_MODE and not raw:
        return {"id": 100000001, "first_name":"Командир", "username":"commander"}
    if not TOKEN or not raw:
        raise HTTPException(401, "Telegram authorization required")
    try:
        pairs=dict(parse_qsl(raw, keep_blank_values=True))
        received=pairs.pop("hash")
        auth_date=int(pairs.get("auth_date","0"))
        if abs(time.time()-auth_date)>86400:
            raise ValueError("Expired initData")
        data_check="\n".join(f"{k}={v}" for k,v in sorted(pairs.items()))
        secret=hmac.new(b"WebAppData",TOKEN.encode(),hashlib.sha256).digest()
        expected=hmac.new(secret,data_check.encode(),hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected,received):
            raise ValueError("Invalid signature")
        user=json.loads(pairs["user"])
        return user
    except Exception as e:
        raise HTTPException(401, "Invalid or expired Telegram initData") from e

def sql(query):
    return query.replace("?", "%s") if USE_POSTGRES else query

def get_player(user):
    uid=int(user["id"]); now=time.time()
    with db() as c:
        row=c.execute(sql("SELECT * FROM players WHERE user_id=?"),(uid,)).fetchone()
        if row is None:
            c.execute(sql("INSERT INTO players(user_id,username,first_name,created_at,updated_at,last_seen) VALUES(?,?,?,?,?,?)"),
                      (uid,user.get("username"),user.get("first_name","Командир"),now,now,now))
            row=c.execute(sql("SELECT * FROM players WHERE user_id=?"),(uid,)).fetchone()
        else:
            c.execute(sql("UPDATE players SET username=?,first_name=?,updated_at=? WHERE user_id=?"),
                      (user.get("username"),user.get("first_name","Командир"),now,uid))
    return dict(row)

def rate(levels):
    return sum((levels.get(u["id"],0) or 0)*u["rate"] for u in UPGRADES)
def player_level(total):
    return 1+int(math.sqrt(max(0,total)/100))
def cost(u, levels):
    return math.ceil(u["base"]*(u["growth"]**levels.get(u["id"],0)))
def award_achievements(p):
    levels=json.loads(p["levels"]); unlocked=set(json.loads(p["achievements"]))
    eps=rate(levels); lvl=player_level(p["total"])
    values={"total":p["total"],"clicks":p["clicks"],"bought":p["bought"],"eps":eps,"level":lvl}
    for aid,_,_,_,field,target in ACHIEVEMENTS:
        if values[field]>=target: unlocked.add(aid)
    return sorted(unlocked)

def save_state(uid, energy, total, clicks, bought, levels, achievements, daily_at=None):
    now=time.time()
    with db() as c:
        if daily_at is None:
            c.execute(sql("""UPDATE players SET energy=?,total=?,clicks=?,bought=?,levels=?,achievements=?,updated_at=?,last_seen=? WHERE user_id=?"""),
                (max(0,energy),max(0,total),clicks,bought,json.dumps(levels),json.dumps(achievements),now,now,uid))
        else:
            c.execute(sql("""UPDATE players SET energy=?,total=?,clicks=?,bought=?,levels=?,achievements=?,daily_at=?,updated_at=?,last_seen=? WHERE user_id=?"""),
                (max(0,energy),max(0,total),clicks,bought,json.dumps(levels),json.dumps(achievements),daily_at,now,now,uid))

def state_for(user):
    p=get_player(user); now=time.time()
    levels=json.loads(p["levels"]); offline=min(86400,max(0,now-p["last_seen"]-2))*rate(levels)*0.5
    energy=p["energy"]+offline; total=p["total"]+offline
    ach=award_achievements({**p,"energy":energy,"total":total})
    save_state(p["user_id"],energy,total,p["clicks"],p["bought"],levels,ach)
    return make_state({**p,"energy":energy,"total":total,"achievements":json.dumps(ach)},offline)

def make_state(p, offline=0):
    levels=json.loads(p["levels"]); unlocked=json.loads(p["achievements"])
    eps=rate(levels); lvl=player_level(p["total"])
    return {"energy":round(p["energy"],3),"total":round(p["total"],3),"clicks":p["clicks"],
      "bought":p["bought"],"levels":levels,"eps":round(eps,2),"click_power":1+int(p["bought"]/5),
      "level":lvl,"offline":round(offline,2),"achievements":unlocked,
      "upgrades":[{**u,"owned":levels.get(u["id"],0),"cost":cost(u,levels)} for u in UPGRADES],
      "achievement_catalog":[{"id":a[0],"name":a[1],"desc":a[2],"icon":a[3],"unlocked":a[0] in unlocked} for a in ACHIEVEMENTS],
      "daily_available":p["daily_at"] != datetime.now(timezone.utc).date().isoformat()}

class Action(BaseModel):
    action: str
    upgrade_id: str | None = None

@asynccontextmanager
async def lifespan(app):
    init_db()
    yield
app=FastAPI(title="Cosmic Clicker API",lifespan=lifespan)
app.mount("/static",StaticFiles(directory=ROOT/"web"),name="static")

@app.get("/health")
def health():
    # Never expose credentials or the database URL in health output.
    return {"status": "ok", "database": "postgresql" if USE_POSTGRES else "sqlite"}

@app.get("/")
def index(): return FileResponse(ROOT/"web"/"index.html")

def auth(authorization):
    raw=authorization.removeprefix("tma ").strip() if authorization else ""
    return validate_init_data(raw)

@app.get("/api/state")
def api_state(authorization: str | None=Header(default=None)):
    return state_for(auth(authorization))

@app.post("/api/action")
def api_action(body:Action,authorization: str | None=Header(default=None)):
    user=auth(authorization); p=get_player(user); levels=json.loads(p["levels"])
    now=time.time(); offline=min(86400,max(0,now-p["last_seen"]-2))*rate(levels)*0.5
    energy=p["energy"]+offline; total=p["total"]+offline
    clicks=p["clicks"]; bought=p["bought"]; daily=p["daily_at"]
    if body.action=="click":
        amount=1+int(bought/5); energy+=amount; total+=amount; clicks+=1
    elif body.action=="buy":
        u=next((x for x in UPGRADES if x["id"]==body.upgrade_id),None)
        if not u: raise HTTPException(400,"Unknown upgrade")
        price=cost(u,levels)
        if energy<price: raise HTTPException(400,"Not enough energy")
        energy-=price; levels[u["id"]]=levels.get(u["id"],0)+1; bought+=1
    elif body.action=="daily":
        today=datetime.now(timezone.utc).date().isoformat()
        if daily==today: raise HTTPException(400,"Daily reward already claimed")
        energy+=250; total+=250; daily=today
    else: raise HTTPException(400,"Unknown action")
    temp={**p,"energy":energy,"total":total,"clicks":clicks,"bought":bought,"levels":json.dumps(levels)}
    achievements=award_achievements(temp)
    save_state(p["user_id"],energy,total,clicks,bought,levels,achievements,daily)
    fresh=get_player(user)
    return make_state(fresh)

@app.get("/api/leaderboard")
def leaderboard(authorization: str | None=Header(default=None)):
    auth(authorization)
    with db() as c:
        rows=c.execute(sql("SELECT first_name,username,total FROM players ORDER BY total DESC LIMIT 10")).fetchall()
    return [{"name":r["first_name"] or r["username"] or "Командир","total":int(r["total"])} for r in rows]

bot=None
dp=Dispatcher()
@dp.message(CommandStart())
async def start(message:Message):
    kb=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🚀 Открыть COSMIC CLICKER",web_app=WebAppInfo(url=WEBAPP_URL))]])
    await message.answer("🌌 <b>COSMIC CLICKER</b>\n\nКомандир, твоя галактика ждёт! Добывай энергию, строй станции и развивай империю.",reply_markup=kb,parse_mode=ParseMode.HTML)
@dp.message(Command("top"))
async def top(message:Message):
    with db() as c: rows=c.execute(sql("SELECT first_name,total FROM players ORDER BY total DESC LIMIT 10")).fetchall()
    text="🏆 <b>ТОП КОМАНДИРОВ</b>\n\n"+"".join(f"{i}. {r['first_name'] or 'Командир'} — {int(r['total']):,} ✨\n" for i,r in enumerate(rows,1))
    await message.answer(text or "Рейтинг пока пуст.",parse_mode=ParseMode.HTML)
@dp.message(Command("help"))
async def help_cmd(message:Message):
    await message.answer("/start — открыть игру\n/top — рейтинг игроков\n/help — помощь")
async def main():
    if not TOKEN or TOKEN.startswith("PASTE_"):
        raise RuntimeError("Укажите BOT_TOKEN в .env")
    global bot
    bot=Bot(TOKEN)
    await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="Играть",web_app=WebAppInfo(url=WEBAPP_URL)))
    await dp.start_polling(bot)
if __name__=="__main__":
    import threading
    import uvicorn
    threading.Thread(target=lambda:uvicorn.run(app,host="0.0.0.0",port=int(os.getenv("PORT",8000)),log_level="info"),daemon=True).start()
    asyncio.run(main())
