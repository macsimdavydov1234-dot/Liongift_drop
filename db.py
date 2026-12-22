"""SQLite: схема и транзакции. Все изменения баланса — через tx() внутри BEGIN IMMEDIATE."""
import sqlite3, time, json
from contextlib import contextmanager
from config import DB_PATH

conn = sqlite3.connect(DB_PATH, isolation_level=None, check_same_thread=False)
conn.row_factory = sqlite3.Row
conn.execute("PRAGMA journal_mode=WAL")
conn.execute("PRAGMA foreign_keys=ON")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(user_id INTEGER PRIMARY KEY, name TEXT, username TEXT, balance INTEGER NOT NULL DEFAULT 0 CHECK(balance>=0),
  created INTEGER, last_seen INTEGER);
CREATE TABLE IF NOT EXISTS inventory(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, gift_id TEXT NOT NULL,
  price INTEGER NOT NULL, animated INTEGER DEFAULT 0, source TEXT, created INTEGER, status TEXT DEFAULT 'own');
CREATE INDEX IF NOT EXISTS inv_u ON inventory(user_id,status);
CREATE TABLE IF NOT EXISTS cases_history(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, name TEXT, gift_id TEXT, price INTEGER,
  source TEXT, source_name TEXT, created INTEGER);
CREATE TABLE IF NOT EXISTS giveaways(id INTEGER PRIMARY KEY AUTOINCREMENT, creator_id INTEGER, by_dev INTEGER DEFAULT 0, prize_type TEXT,
  prize_stars INTEGER, prize_inv_id INTEGER, prize_gift_id TEXT, ticket_price INTEGER, ends_at INTEGER, status TEXT DEFAULT 'active',
  winner_id INTEGER, created INTEGER);
CREATE TABLE IF NOT EXISTS giveaway_tickets(id INTEGER PRIMARY KEY AUTOINCREMENT, giveaway_id INTEGER, user_id INTEGER, created INTEGER);
CREATE TABLE IF NOT EXISTS admins(user_id INTEGER PRIMARY KEY, granted_by INTEGER, created INTEGER);
CREATE TABLE IF NOT EXISTS admin_chat_messages(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, name TEXT, text TEXT,
  kind TEXT DEFAULT 'msg', created INTEGER);
CREATE TABLE IF NOT EXISTS admin_log(id INTEGER PRIMARY KEY AUTOINCREMENT, admin_id INTEGER, action TEXT, details TEXT, created INTEGER);
CREATE TABLE IF NOT EXISTS animated_gifts(gift_id TEXT PRIMARY KEY, anim TEXT, tier INTEGER, name TEXT, price INTEGER);
CREATE TABLE IF NOT EXISTS event_progress(user_id INTEGER PRIMARY KEY, snowflakes INTEGER DEFAULT 0 CHECK(snowflakes>=0),
  earned_total INTEGER DEFAULT 0, house_level INTEGER DEFAULT 0, upgrades TEXT DEFAULT '[]', last_daily TEXT, last_free_spin TEXT,
  extra_spins INTEGER DEFAULT 0, spin_progress INTEGER DEFAULT 0, last_tree_spin TEXT, burned INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS transactions(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, delta INTEGER, reason TEXT, created INTEGER);
CREATE TABLE IF NOT EXISTS mines_games(user_id INTEGER PRIMARY KEY, bet INTEGER, mines TEXT, opened TEXT, n_mines INTEGER, created INTEGER);
CREATE TABLE IF NOT EXISTS reindeer(day TEXT PRIMARY KEY, appear_at INTEGER, x REAL, y REAL, caught_by INTEGER, caught_name TEXT, prize TEXT);
CREATE TABLE IF NOT EXISTS payments(charge_id TEXT PRIMARY KEY, user_id INTEGER, amount INTEGER, payload TEXT, created INTEGER,
  refunded INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS withdrawals(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, amount INTEGER, status TEXT DEFAULT 'pending',
  note TEXT, created INTEGER, decided INTEGER);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
"""
conn.executescript(SCHEMA)

def now(): return int(time.time())

@contextmanager
def tx():
    """Атомарная транзакция. Любое исключение => ROLLBACK."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise

def one(sql, *a):
    r = conn.execute(sql, a).fetchone()
    return dict(r) if r else None

def all_(sql, *a):
    return [dict(r) for r in conn.execute(sql, a).fetchall()]

def get_setting(k, default=None):
    r = one("SELECT value FROM settings WHERE key=?", k)
    return r["value"] if r else default

def set_setting(k, v):
    conn.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, str(v)))

def seed_animated():
    from catalog import GIFTS
    for g in GIFTS.values():
        if g["animated"]:
            conn.execute("INSERT OR REPLACE INTO animated_gifts VALUES(?,?,?,?,?)", (g["id"], g["anim"], g["tier"], g["name"], g["price"]))
seed_animated()
