"""Все настройки берутся из .env (см. .env.example)."""
import os
from datetime import datetime
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

def _b(name, default="0"):
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "0") or 0)          # владелец (разработчик)
WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip()          # https-ссылка на Mini App
HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8080"))
DB_PATH = os.getenv("DB_PATH", os.path.join(os.path.dirname(__file__), "data.db"))
TEST_MODE = _b("TEST_MODE", "1")
START_BALANCE = 10_000 if TEST_MODE else 0
EVENT_START = datetime.fromisoformat(os.getenv("EVENT_START", "2026-12-01T00:00:00"))
EVENT_END = datetime.fromisoformat(os.getenv("EVENT_END", "2027-01-14T23:59:59"))
BET_MIN = int(os.getenv("BET_MIN", "10"))
BET_MAX = int(os.getenv("BET_MAX", "100000"))
CASE_DROP_CAP = 80_000          # ЖЁСТКОЕ правило: из кейсов не выпадает ничего дороже
GIVEAWAY_FEE = 0.05             # комиссия 5% для розыгрышей игроков
INITDATA_MAX_AGE = 24 * 3600    # срок жизни initData, сек
SERVE_WEBAPP = _b("SERVE_WEBAPP", "1")  # раздавать webapp/ с того же сервера
TOPUP_MIN = int(os.getenv("TOPUP_MIN", "1"))
TOPUP_MAX = int(os.getenv("TOPUP_MAX", "100000"))
WITHDRAW_MIN = int(os.getenv("WITHDRAW_MIN", "1000"))
