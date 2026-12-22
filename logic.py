"""Игровая логика. Весь RNG — только здесь (secrets.SystemRandom), все изменения — внутри db.tx()."""
import json, secrets, hashlib
from datetime import datetime, date, timedelta
import config as C
from catalog import GIFTS, CASES, SHOP, HOUSE_LEVELS, HOUSE_UPGRADES, WHEEL, sell_price
from db import tx, one, all_, now, conn, get_setting

rng = secrets.SystemRandom()

class GameError(Exception):
    pass

# ---------- пользователи / админы ----------
def ensure_user(uid, name, username=None):
    with tx() as c:
        r = c.execute("SELECT user_id FROM users WHERE user_id=?", (uid,)).fetchone()
        if not r:
            c.execute("INSERT INTO users(user_id,name,username,balance,created,last_seen) VALUES(?,?,?,?,?,?)",
                      (uid, name, username, C.START_BALANCE, now(), now()))
            if C.START_BALANCE:
                c.execute("INSERT INTO transactions(user_id,delta,reason,created) VALUES(?,?,?,?)", (uid, C.START_BALANCE, "test_start", now()))
        else:
            c.execute("UPDATE users SET name=?,username=?,last_seen=? WHERE user_id=?", (name, username, now(), uid))
        c.execute("INSERT OR IGNORE INTO event_progress(user_id) VALUES(?)", (uid,))

def is_owner(uid): return C.ADMIN_ID and uid == C.ADMIN_ID
def is_admin(uid):
    return bool(is_owner(uid) or one("SELECT 1 AS x FROM admins WHERE user_id=?", uid))

def maintenance(): return get_setting("maintenance", "0") == "1"

def change_balance(c, uid, delta, reason):
    """Единственная точка изменения баланса. Проверка на достаточность средств."""
    delta = int(delta)
    if delta < 0:
        cur = c.execute("UPDATE users SET balance=balance+? WHERE user_id=? AND balance>=?", (delta, uid, -delta))
        if cur.rowcount != 1:
            raise GameError("Недостаточно звёзд")
    else:
        cur = c.execute("UPDATE users SET balance=balance+? WHERE user_id=?", (delta, uid))
        if cur.rowcount != 1:
            raise GameError("Пользователь не найден")
    c.execute("INSERT INTO transactions(user_id,delta,reason,created) VALUES(?,?,?,?)", (uid, delta, reason, now()))

def balance(uid):
    r = one("SELECT balance FROM users WHERE user_id=?", uid)
    return r["balance"] if r else 0

def check_bet(bet):
    try: bet = int(bet)
    except Exception: raise GameError("Неверная ставка")
    if bet < C.BET_MIN or bet > C.BET_MAX:
        raise GameError(f"Ставка от {C.BET_MIN} до {C.BET_MAX} ⭐")
    return bet

def add_item(c, uid, gift_id, source):
    g = GIFTS[gift_id]
    cur = c.execute("INSERT INTO inventory(user_id,gift_id,price,animated,source,created) VALUES(?,?,?,?,?,?)",
                    (uid, gift_id, g["price"], int(g["animated"]), source, now()))
    return cur.lastrowid

def feed(c, uid, gift_id, price, source, source_name):
    name = (c.execute("SELECT name FROM users WHERE user_id=?", (uid,)).fetchone() or ["Игрок"])[0]
    c.execute("INSERT INTO cases_history(user_id,name,gift_id,price,source,source_name,created) VALUES(?,?,?,?,?,?,?)",
              (uid, name, gift_id, price, source, source_name, now()))

def take_items(c, uid, inv_ids):
    rows = []
    for i in inv_ids:
        r = c.execute("SELECT * FROM inventory WHERE id=? AND user_id=? AND status='own'", (int(i), uid)).fetchone()
        if not r: raise GameError("Предмет не найден в инвентаре")
        rows.append(dict(r))
    for r in rows:
        c.execute("UPDATE inventory SET status='used' WHERE id=?", (r["id"],))
    return rows

# ---------- ивент ----------
def event_active(t=None):
    t = t or datetime.now()
    return C.EVENT_START <= t <= C.EVENT_END

def ev_row(c, uid):
    c.execute("INSERT OR IGNORE INTO event_progress(user_id) VALUES(?)", (uid,))
    r = dict(c.execute("SELECT * FROM event_progress WHERE user_id=?", (uid,)).fetchone())
    r["upgrades"] = json.loads(r["upgrades"] or "[]")
    if not event_active() and datetime.now() > C.EVENT_END and r["snowflakes"] and not r["burned"]:
        c.execute("UPDATE event_progress SET snowflakes=0, burned=1 WHERE user_id=?", (uid,))  # сгорание после ивента
        r["snowflakes"] = 0
    return r

def add_snow(c, uid, n, apply_bonus=True):
    if not event_active() or n <= 0: return 0
    r = ev_row(c, uid)
    if apply_bonus and "garland" in r["upgrades"]:
        n = int(n * (1.2 + 0.1 * r["house_level"]))
    c.execute("UPDATE event_progress SET snowflakes=snowflakes+?, earned_total=earned_total+? WHERE user_id=?", (n, n, uid))
    return n

def spend_snow(c, uid, n):
    cur = c.execute("UPDATE event_progress SET snowflakes=snowflakes-? WHERE user_id=? AND snowflakes>=?", (n, uid, n))
    if cur.rowcount != 1: raise GameError("Недостаточно снежинок")

def activity(c, uid, pts=1):
    """Каждые 10 очков активности — +1 спин Санта-рулетки."""
    if not event_active(): return
    c.execute("UPDATE event_progress SET spin_progress=spin_progress+? WHERE user_id=?", (pts, uid))
    r = c.execute("SELECT spin_progress FROM event_progress WHERE user_id=?", (uid,)).fetchone()
    if r and r[0] >= 10:
        c.execute("UPDATE event_progress SET spin_progress=spin_progress-10, extra_spins=extra_spins+1 WHERE user_id=?", (uid,))

def daily_login(uid):
    today = date.today().isoformat()
    with tx() as c:
        r = ev_row(c, uid)
        if r["last_daily"] != today and event_active():
            c.execute("UPDATE event_progress SET last_daily=? WHERE user_id=?", (today, uid))
            return add_snow(c, uid, 50)
    return 0

# ---------- кейсы ----------
def case_price(uid, case):
    p = case["price"]
    if case["event"]:
        r = one("SELECT upgrades,house_level FROM event_progress WHERE user_id=?", uid)
        if r and "deer" in json.loads(r["upgrades"] or "[]"):
            p = int(p * (0.9 - 0.05 * r["house_level"]))
    return p

def roll_table(table, rare_boost=1.0, ref_price=0):
    if rare_boost != 1.0:
        table = [(g, p * (rare_boost if GIFTS[g]["price"] > ref_price * 3 else 1)) for g, p in table]
    tot = sum(p for _, p in table)
    x = rng.random() * tot
    for g, p in table:
        x -= p
        if x <= 0: return g
    return table[-1][0]

def open_case(uid, case_id):
    case = CASES.get(case_id)
    if not case: raise GameError("Кейс не найден")
    if case["event"] and not event_active(): raise GameError("Ивент-кейс недоступен")
    with tx() as c:
        price = case_price(uid, case)
        change_balance(c, uid, -price, f"case:{case_id}")
        boost = 1.0
        ev = ev_row(c, uid)
        if "snowman" in ev["upgrades"]:
            boost = 1.15 + 0.05 * ev["house_level"]
        gid = roll_table(case["table"], boost, case["price"])
        g = GIFTS[gid]
        if g["price"] > C.CASE_DROP_CAP:  # жёсткая защита: такого не может быть
            raise GameError("internal: drop cap")
        inv = add_item(c, uid, gid, "case")
        feed(c, uid, gid, g["price"], "case", case["name"])
        snow = add_snow(c, uid, 5 + case["price"] // 2000)
        activity(c, uid, 1)
    # для анимации ленты — набор случайных предметов из таблицы
    strip = [roll_table(case["table"]) for _ in range(40)]
    return dict(gift=g, inv_id=inv, strip=strip, snow=snow, price=price)

# ---------- инвентарь ----------
def sell(uid, inv_ids):
    with tx() as c:
        rows = take_items(c, uid, inv_ids)
        total = sum(sell_price(GIFTS[r["gift_id"]]) for r in rows)
        c.execute(f"UPDATE inventory SET status='sold' WHERE id IN ({','.join('?'*len(rows))})", [r["id"] for r in rows])
        change_balance(c, uid, total, "sell")
    return total

def inventory(uid):
    rows = all_("SELECT id,gift_id,price,animated,source,created FROM inventory WHERE user_id=? AND status='own' ORDER BY price DESC,id DESC", uid)
    for r in rows:
        r["gift"] = GIFTS.get(r["gift_id"]); r["sell"] = sell_price(r["gift"])
    return rows

# ---------- апгрейд ----------
def upgrade_chance(src_price, tgt_price):
    return max(0.01, min(0.75, src_price / tgt_price * 0.9))

def upgrade(uid, inv_id, target_id):
    t = GIFTS.get(target_id)
    if not t or t["id"].startswith("x_") or t["id"] in ("a_aurora", "a_fireworks"):
        raise GameError("Цель недоступна")
    with tx() as c:
        src = take_items(c, uid, [inv_id])[0]
        if t["price"] <= src["price"]: raise GameError("Цель должна быть дороже")
        ch = upgrade_chance(src["price"], t["price"])
        roll = rng.random()
        ok = roll < ch
        if ok:
            add_item(c, uid, t["id"], "upgrade")
            feed(c, uid, t["id"], t["price"], "upgrade", "Апгрейд")
        activity(c, uid, 1)
    return dict(success=ok, chance=ch, roll=roll, target=t, source=GIFTS[src["gift_id"]])

# ---------- контракты ----------
CONTRACT_FAIL = 0.25
def contract(uid, inv_ids):
    inv_ids = list(dict.fromkeys(inv_ids))
    if not 3 <= len(inv_ids) <= 5: raise GameError("Нужно от 3 до 5 предметов")
    with tx() as c:
        rows = take_items(c, uid, inv_ids)
        total = sum(r["price"] for r in rows)
        activity(c, uid, 1)
        if rng.random() < CONTRACT_FAIL:
            return dict(success=False, total=total)
        mult = rng.uniform(1.2, 2.0)
        goal = total * mult
        pool = [g for g in GIFTS.values() if not g["id"].startswith("x_") and g["id"] not in ("a_aurora", "a_fireworks")]
        cands = sorted(pool, key=lambda g: abs(g["price"] - goal))[:3]
        g = rng.choice(cands)
        add_item(c, uid, g["id"], "contract")
        feed(c, uid, g["id"], g["price"], "contract", "Контракт")
    return dict(success=True, total=total, mult=round(mult, 2), gift=g)

# ---------- мини-игры ----------
SLOT_SYMBOLS = [("🍒", 30, 3), ("🍋", 25, 5), ("🔔", 18, 10), ("⭐", 12, 20), ("💎", 6, 50), ("7️⃣", 3, 100)]
def slots(uid, bet):
    bet = check_bet(bet)
    syms = [s[0] for s in SLOT_SYMBOLS]; w = [s[1] for s in SLOT_SYMBOLS]
    reels = rng.choices(syms, weights=w, k=3)
    mult = 0
    if reels[0] == reels[1] == reels[2]:
        mult = dict((s[0], s[2]) for s in SLOT_SYMBOLS)[reels[0]]
    elif reels[0] == reels[1] or reels[1] == reels[2]:
        mult = 1.5 if reels[1] != "🍒" else 1.2
    elif "🍒" in reels and reels.count("🍒") == 1 and reels[0] == "🍒":
        mult = 0.5
    return _settle(uid, bet, mult, "slots", extra=dict(reels=reels))

PLINKO_MULTS = [10, 5, 2, 1.5, 0, 1.5, 2, 5, 10]
PLINKO_W = [0.25, 1, 6, 17.5, 50.5, 17.5, 6, 1, 0.25]  # RTP ≈ 0.915
def plinko(uid, bet):
    bet = check_bet(bet)
    slot = rng.choices(range(9), weights=PLINKO_W)[0]
    # путь из 8 шагов (0=влево,1=вправо), сумма = slot
    path = [1] * slot + [0] * (8 - slot); rng.shuffle(path)
    return _settle(uid, bet, PLINKO_MULTS[slot], "plinko", extra=dict(slot=slot, path=path))

def _settle(uid, bet, mult, game, extra):
    with tx() as c:
        change_balance(c, uid, -bet, f"{game}:bet")
        win = int(bet * mult)
        if win: change_balance(c, uid, win, f"{game}:win")
        snow = add_snow(c, uid, 2) if win > bet else 0
        activity(c, uid, 1)
    return dict(mult=mult, win=win, bet=bet, snow=snow, balance=balance(uid), **extra)

def mines_mult(n_mines, opened):
    m = 1.0
    for i in range(opened):
        m *= (25 - i) / (25 - n_mines - i)
    return round(m * 0.97, 4) if opened else 1.0

def mines_start(uid, bet, n_mines):
    bet = check_bet(bet)
    n_mines = int(n_mines)
    if not 1 <= n_mines <= 24: raise GameError("Мин от 1 до 24")
    with tx() as c:
        if c.execute("SELECT 1 FROM mines_games WHERE user_id=?", (uid,)).fetchone():
            raise GameError("Завершите текущую игру")
        change_balance(c, uid, -bet, "mines:bet")
        mines = rng.sample(range(25), n_mines)
        c.execute("INSERT INTO mines_games VALUES(?,?,?,?,?,?)", (uid, bet, json.dumps(mines), "[]", n_mines, now()))
        activity(c, uid, 1)
    return dict(bet=bet, n_mines=n_mines, opened=[], mult=1.0, balance=balance(uid))

def mines_state(uid):
    r = one("SELECT * FROM mines_games WHERE user_id=?", uid)
    if not r: return None
    op = json.loads(r["opened"])
    return dict(bet=r["bet"], n_mines=r["n_mines"], opened=op, mult=mines_mult(r["n_mines"], len(op)),
                next_mult=mines_mult(r["n_mines"], len(op) + 1))

def mines_open(uid, cell):
    cell = int(cell)
    if not 0 <= cell < 25: raise GameError("Неверная клетка")
    with tx() as c:
        r = c.execute("SELECT * FROM mines_games WHERE user_id=?", (uid,)).fetchone()
        if not r: raise GameError("Нет активной игры")
        mines = json.loads(r["mines"]); op = json.loads(r["opened"])
        if cell in op: raise GameError("Уже открыто")
        if cell in mines:
            c.execute("DELETE FROM mines_games WHERE user_id=?", (uid,))
            return dict(boom=True, mines=mines, opened=op, balance=balance(uid))
        op.append(cell)
        c.execute("UPDATE mines_games SET opened=? WHERE user_id=?", (json.dumps(op), uid))
        if len(op) == 25 - r["n_mines"]:
            pass
    st = mines_state(uid)
    if len(op) == 25 - r["n_mines"]:
        res = mines_cashout(uid); res["auto"] = True; return res
    return dict(boom=False, **st)

def mines_cashout(uid):
    with tx() as c:
        r = c.execute("SELECT * FROM mines_games WHERE user_id=?", (uid,)).fetchone()
        if not r: raise GameError("Нет активной игры")
        op = json.loads(r["opened"])
        if not op: raise GameError("Откройте хотя бы одну клетку")
        mult = mines_mult(r["n_mines"], len(op))
        win = int(r["bet"] * mult)
        c.execute("DELETE FROM mines_games WHERE user_id=?", (uid,))
        change_balance(c, uid, win, "mines:win")
        add_snow(c, uid, 2)
    return dict(cashout=True, win=win, mult=mult, mines=json.loads(r["mines"]), balance=balance(uid))

# ---------- розыгрыши ----------
def create_giveaway(uid, prize_type, ticket_price, minutes, stars=0, inv_id=None, gift_id=None, by_dev=False):
    ticket_price = int(ticket_price); minutes = int(minutes)
    if not 1 <= ticket_price <= C.BET_MAX: raise GameError("Цена билета от 1 до %d" % C.BET_MAX)
    if not 1 <= minutes <= 60 * 24 * 14: raise GameError("Срок от 1 минуты до 14 дней")
    with tx() as c:
        pinv = None; pgift = None; pst = 0
        if prize_type == "stars":
            pst = int(stars)
            if pst < 100: raise GameError("Приз минимум 100 ⭐")
            value = pst
            if not by_dev: change_balance(c, uid, -pst, "giveaway:prize")
        elif prize_type == "gift":
            if by_dev:
                g = GIFTS.get(gift_id)
                if not g: raise GameError("Подарок не найден")
                pgift = g["id"]
            else:
                r = take_items(c, uid, [inv_id])[0]
                c.execute("UPDATE inventory SET status='giveaway' WHERE id=?", (r["id"],))
                pinv = r["id"]; pgift = r["gift_id"]
            value = GIFTS[pgift]["price"]
        else:
            raise GameError("Неверный тип приза")
        fee = 0
        if not by_dev:
            fee = max(1, int(round(value * C.GIVEAWAY_FEE)))
            change_balance(c, uid, -fee, "giveaway:fee")
        cur = c.execute("INSERT INTO giveaways(creator_id,by_dev,prize_type,prize_stars,prize_inv_id,prize_gift_id,ticket_price,ends_at,created)"
                        " VALUES(?,?,?,?,?,?,?,?,?)", (uid, int(by_dev), prize_type, pst, pinv, pgift, ticket_price, now() + minutes * 60, now()))
    return dict(id=cur.lastrowid, fee=fee)

def buy_tickets(uid, gid, n=1):
    n = int(n)
    if not 1 <= n <= 100: raise GameError("От 1 до 100 билетов")
    with tx() as c:
        g = c.execute("SELECT * FROM giveaways WHERE id=? AND status='active'", (gid,)).fetchone()
        if not g or g["ends_at"] <= now(): raise GameError("Розыгрыш завершён")
        if g["creator_id"] == uid and not g["by_dev"]: raise GameError("Нельзя участвовать в своём розыгрыше")
        cost = g["ticket_price"] * n
        change_balance(c, uid, -cost, f"giveaway:{gid}:tickets")
        if not g["by_dev"]:
            change_balance(c, g["creator_id"], cost, f"giveaway:{gid}:income")
        for _ in range(n):
            c.execute("INSERT INTO giveaway_tickets(giveaway_id,user_id,created) VALUES(?,?,?)", (gid, uid, now()))
    return dict(ok=True, cost=cost)

def finish_giveaways():
    """Вызывается фоном. Возвращает список (giveaway, winner_id) для уведомлений."""
    out = []
    for g in all_("SELECT * FROM giveaways WHERE status='active' AND ends_at<=?", now()):
        with tx() as c:
            tickets = [r[0] for r in c.execute("SELECT user_id FROM giveaway_tickets WHERE giveaway_id=?", (g["id"],))]
            if tickets:
                w = rng.choice(tickets)
                if g["prize_type"] == "stars":
                    change_balance(c, w, g["prize_stars"], f"giveaway:{g['id']}:win")
                    feed(c, w, None, g["prize_stars"], "giveaway", f"Розыгрыш #{g['id']} — {g['prize_stars']} ⭐")
                else:
                    if g["prize_inv_id"]:
                        c.execute("UPDATE inventory SET user_id=?, status='own', source='giveaway' WHERE id=?", (w, g["prize_inv_id"]))
                    else:
                        add_item(c, w, g["prize_gift_id"], "giveaway")
                    feed(c, w, g["prize_gift_id"], GIFTS[g["prize_gift_id"]]["price"], "giveaway", f"Розыгрыш #{g['id']}")
                c.execute("UPDATE giveaways SET status='done', winner_id=? WHERE id=?", (w, g["id"]))
            else:  # возврат приза
                if not g["by_dev"]:
                    if g["prize_type"] == "stars":
                        change_balance(c, g["creator_id"], g["prize_stars"], f"giveaway:{g['id']}:refund")
                    elif g["prize_inv_id"]:
                        c.execute("UPDATE inventory SET status='own' WHERE id=?", (g["prize_inv_id"],))
                c.execute("UPDATE giveaways SET status='cancelled' WHERE id=?", (g["id"],))
                w = None
        out.append((g, w))
    return out

def list_giveaways(uid):
    rows = all_("SELECT g.*, u.name AS creator_name, (SELECT COUNT(*) FROM giveaway_tickets t WHERE t.giveaway_id=g.id) AS tickets,"
                " (SELECT COUNT(*) FROM giveaway_tickets t WHERE t.giveaway_id=g.id AND t.user_id=?) AS my,"
                " w.name AS winner_name FROM giveaways g LEFT JOIN users u ON u.user_id=g.creator_id LEFT JOIN users w ON w.user_id=g.winner_id"
                " WHERE g.status='active' OR g.created>? ORDER BY g.status='active' DESC, g.id DESC LIMIT 40", uid, now() - 86400 * 2)
    for r in rows:
        r["gift"] = GIFTS.get(r["prize_gift_id"]) if r["prize_gift_id"] else None
    return rows

# ---------- топ / лента ----------
def top():
    drops = all_("SELECT user_id, name, MAX(price) AS value, gift_id FROM cases_history WHERE gift_id IS NOT NULL GROUP BY user_id ORDER BY value DESC LIMIT 20")
    for r in drops: r["gift"] = GIFTS.get(r["gift_id"])
    inv = all_("SELECT i.user_id, u.name, SUM(i.price) AS value, COUNT(*) AS cnt FROM inventory i JOIN users u ON u.user_id=i.user_id"
               " WHERE i.status='own' GROUP BY i.user_id ORDER BY value DESC LIMIT 20")
    return dict(drops=drops, inventory=inv)

def best_today():
    start = int(datetime.combine(date.today(), datetime.min.time()).timestamp())
    r = one("SELECT * FROM cases_history WHERE source IN ('upgrade','contract') AND created>=? AND gift_id IS NOT NULL ORDER BY price DESC LIMIT 1", start)
    if r: r["gift"] = GIFTS.get(r["gift_id"])
    return r

def feed_since(since):
    rows = all_("SELECT * FROM cases_history WHERE id>? ORDER BY id DESC LIMIT 30", int(since))
    for r in rows: r["gift"] = GIFTS.get(r["gift_id"]) if r["gift_id"] else None
    return rows[::-1]

# ---------- ивент: домик, лавка, рулетка, олень ----------
def event_info(uid):
    with tx() as c:
        r = ev_row(c, uid)
    days_left = (C.EVENT_END - datetime.now()).total_seconds() / 86400
    today = date.today().isoformat()
    free = r["last_free_spin"] != today
    tree = "tree" in r["upgrades"] and r["last_tree_spin"] != today
    lvl = r["house_level"]
    return dict(active=event_active(), start=C.EVENT_START.isoformat(), end=C.EVENT_END.isoformat(),
                warn_burn=event_active() and days_left <= 3, days_left=round(days_left, 2),
                snowflakes=r["snowflakes"], earned=r["earned_total"], house_level=lvl, house_name=HOUSE_LEVELS[lvl][0],
                next_level=(HOUSE_LEVELS[lvl + 1] if lvl + 1 < len(HOUSE_LEVELS) else None),
                upgrades=r["upgrades"], all_upgrades={k: dict(name=v[0], cost=v[1], desc=v[2]) for k, v in HOUSE_UPGRADES.items()},
                spins=int(free) + int(tree) + r["extra_spins"], free_spin=free, spin_progress=r["spin_progress"],
                shop=[dict(gift=GIFTS[g], cost=p) for g, p in SHOP], wheel=[dict(type=w[0], label=w[3]) for w in WHEEL])

def need_event():
    if not event_active(): raise GameError("Ивент не активен")

def house_level_up(uid):
    need_event()
    with tx() as c:
        r = ev_row(c, uid)
        if r["house_level"] + 1 >= len(HOUSE_LEVELS): raise GameError("Максимальный уровень")
        cost = HOUSE_LEVELS[r["house_level"] + 1][1]
        spend_snow(c, uid, cost)
        c.execute("UPDATE event_progress SET house_level=house_level+1 WHERE user_id=?", (uid,))

def house_buy(uid, key):
    need_event()
    if key not in HOUSE_UPGRADES: raise GameError("Нет такого улучшения")
    with tx() as c:
        r = ev_row(c, uid)
        if key in r["upgrades"]: raise GameError("Уже куплено")
        spend_snow(c, uid, HOUSE_UPGRADES[key][1])
        c.execute("UPDATE event_progress SET upgrades=? WHERE user_id=?", (json.dumps(r["upgrades"] + [key]), uid))

def shop_buy(uid, gift_id):
    need_event()
    item = dict(SHOP).get(gift_id)
    if not item: raise GameError("Нет в лавке")
    with tx() as c:
        spend_snow(c, uid, item)
        add_item(c, uid, gift_id, "shop")
        feed(c, uid, gift_id, GIFTS[gift_id]["price"], "shop", "Зимняя лавка")
    return GIFTS[gift_id]

def wheel_spin(uid):
    need_event()
    today = date.today().isoformat()
    with tx() as c:
        r = ev_row(c, uid)
        if r["last_free_spin"] != today:
            c.execute("UPDATE event_progress SET last_free_spin=? WHERE user_id=?", (today, uid))
        elif "tree" in r["upgrades"] and r["last_tree_spin"] != today:
            c.execute("UPDATE event_progress SET last_tree_spin=? WHERE user_id=?", (today, uid))
        elif r["extra_spins"] > 0:
            c.execute("UPDATE event_progress SET extra_spins=extra_spins-1 WHERE user_id=?", (uid,))
        else:
            raise GameError("Нет спинов. Бесплатный — завтра, дополнительные — за активность")
        idx = rng.choices(range(len(WHEEL)), weights=[w[2] for w in WHEEL])[0]
        typ, val, _, label = WHEEL[idx]
        if typ == "stars": change_balance(c, uid, val, "wheel")
        elif typ == "snow": add_snow(c, uid, val, apply_bonus=False)
        elif typ == "gift":
            add_item(c, uid, val, "wheel"); feed(c, uid, val, GIFTS[val]["price"], "wheel", "Санта-рулетка")
    return dict(index=idx, type=typ, label=label)

def _reindeer_today(c):
    day = date.today().isoformat()
    r = c.execute("SELECT * FROM reindeer WHERE day=?", (day,)).fetchone()
    if r: return dict(r)
    base = int(datetime.combine(date.today(), datetime.min.time()).timestamp())
    # случайное время между 10:00 и 22:00 (в TEST_MODE — через 1-3 минуты после первого запроса)
    at = now() + rng.randint(60, 180) if C.TEST_MODE else base + rng.randint(10 * 3600, 22 * 3600)
    c.execute("INSERT INTO reindeer(day,appear_at,x,y) VALUES(?,?,?,?)", (day, at, rng.uniform(5, 85), rng.uniform(15, 80)))
    return dict(c.execute("SELECT * FROM reindeer WHERE day=?", (day,)).fetchone())

REINDEER_SHOW = 120
def reindeer_state():
    if not event_active(): return dict(state="off")
    with tx() as c:
        r = _reindeer_today(c)
    t = now()
    if r["caught_by"]: return dict(state="caught", by=r["caught_name"], prize=r["prize"])
    if t < r["appear_at"]: return dict(state="waiting", in_sec=r["appear_at"] - t)
    if t < r["appear_at"] + REINDEER_SHOW:
        return dict(state="active", x=r["x"], y=r["y"], left=r["appear_at"] + REINDEER_SHOW - t)
    return dict(state="gone")

def reindeer_catch(uid):
    need_event()
    with tx() as c:
        r = _reindeer_today(c)
        t = now()
        if not (r["appear_at"] <= t < r["appear_at"] + REINDEER_SHOW): raise GameError("Оленя сейчас нет")
        name = c.execute("SELECT name FROM users WHERE user_id=?", (uid,)).fetchone()[0]
        if rng.random() < 0.1:
            gid = rng.choice(["a_crystal", "sled", "snowglobe"]); prize = GIFTS[gid]["name"]
        else:
            gid = None; n = rng.choice([100, 150, 200, 300]); prize = f"{n} ❄️"
        cur = c.execute("UPDATE reindeer SET caught_by=?, caught_name=?, prize=? WHERE day=? AND caught_by IS NULL", (uid, name, prize, r["day"]))
        if cur.rowcount != 1: raise GameError("Оленя уже поймали!")
        if gid:
            add_item(c, uid, gid, "reindeer"); feed(c, uid, gid, GIFTS[gid]["price"], "reindeer", "Найди оленя")
        else:
            add_snow(c, uid, n, apply_bonus=False)
    return dict(prize=prize)

def event_top():
    rows = all_("SELECT e.user_id, u.name, e.earned_total, e.house_level, e.upgrades FROM event_progress e JOIN users u ON u.user_id=e.user_id"
                " ORDER BY e.earned_total DESC LIMIT 20")
    for r in rows:
        r["upgrades"] = json.loads(r["upgrades"] or "[]"); r["house_name"] = HOUSE_LEVELS[r["house_level"]][0]
    return rows

# ---------- админка ----------
def admin_log(c, admin_id, action, details):
    c.execute("INSERT INTO admin_log(admin_id,action,details,created) VALUES(?,?,?,?)", (admin_id, action, details, now()))

def admin_give_stars(admin_id, uid, amount):
    amount = int(amount)
    if amount == 0 or abs(amount) > 10_000_000: raise GameError("Неверная сумма")
    with tx() as c:
        if not c.execute("SELECT 1 FROM users WHERE user_id=?", (uid,)).fetchone():
            raise GameError("Игрок не найден (должен хотя бы раз открыть бота)")
        change_balance(c, uid, amount, f"admin:{admin_id}")
        admin_log(c, admin_id, "give_stars", f"{uid} {amount}")

def admin_give_gift(admin_id, uid, name):
    from catalog import gift_by_name
    g = gift_by_name(name)
    if not g: raise GameError("Подарок не найден")
    with tx() as c:
        if not c.execute("SELECT 1 FROM users WHERE user_id=?", (uid,)).fetchone():
            raise GameError("Игрок не найден")
        add_item(c, uid, g["id"], "admin")
        admin_log(c, admin_id, "give_gift", f"{uid} {g['id']}")
    return g

def admin_set(admin_id, uid, on):
    with tx() as c:
        if on: c.execute("INSERT OR IGNORE INTO admins VALUES(?,?,?)", (uid, admin_id, now()))
        else: c.execute("DELETE FROM admins WHERE user_id=?", (uid,))
        admin_log(c, admin_id, "grant_admin" if on else "revoke_admin", str(uid))

def stats():
    d = now() - 86400
    return dict(
        players=one("SELECT COUNT(*) n FROM users")["n"],
        active_24h=one("SELECT COUNT(*) n FROM users WHERE last_seen>?", d)["n"],
        cases_24h=one("SELECT COUNT(*) n FROM cases_history WHERE source='case' AND created>?", d)["n"],
        turnover_24h=one("SELECT COALESCE(SUM(ABS(delta)),0) n FROM transactions WHERE created>?", d)["n"],
        spent_24h=one("SELECT COALESCE(-SUM(delta),0) n FROM transactions WHERE delta<0 AND created>?", d)["n"],
        total_balance=one("SELECT COALESCE(SUM(balance),0) n FROM users")["n"],
        giveaways_active=one("SELECT COUNT(*) n FROM giveaways WHERE status='active'")["n"],
    )

def stats_text():
    s = stats()
    return (f"📊 Статистика\nИгроков: {s['players']} (активны 24ч: {s['active_24h']})\nКейсов за 24ч: {s['cases_24h']}\n"
            f"Оборот звёзд 24ч: {s['turnover_24h']} ⭐ (потрачено {s['spent_24h']} ⭐)\nСумма балансов: {s['total_balance']} ⭐\n"
            f"Активных розыгрышей: {s['giveaways_active']}")
