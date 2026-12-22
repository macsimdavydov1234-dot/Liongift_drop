"""aiohttp API для Mini App. Авторизация — проверка подписи Telegram WebApp initData (HMAC-SHA256)."""
import hmac, hashlib, json, time, logging, os
from urllib.parse import parse_qsl
from aiohttp import web
import config as C
import logic as L
from catalog import GIFTS, CASES, sell_price
from db import tx, one, all_, now, set_setting

log = logging.getLogger("api")

def validate_init_data(init_data: str, token: str = None):
    token = token or C.BOT_TOKEN
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
    except Exception:
        return None
    h = pairs.pop("hash", None)
    if not h: return None
    dcs = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, h): return None
    if time.time() - int(pairs.get("auth_date", 0)) > C.INITDATA_MAX_AGE: return None
    try:
        return json.loads(pairs["user"])
    except Exception:
        return None

def jerr(msg, status=400): return web.json_response({"ok": False, "error": msg}, status=status)

@web.middleware
async def mw(request, handler):
    if request.method == "OPTIONS":
        resp = web.Response()
    elif request.path.startswith("/api/"):
        try:
            u = validate_init_data(request.headers.get("X-Init-Data", ""))
            if not u: resp = jerr("Ошибка авторизации Telegram", 401)
            else:
                uid = int(u["id"])
                name = (u.get("first_name", "") + " " + u.get("last_name", "")).strip() or u.get("username") or f"id{uid}"
                L.ensure_user(uid, name, u.get("username"))
                request["uid"] = uid; request["name"] = name
                if L.maintenance() and not L.is_admin(uid) and request.path != "/api/me":
                    resp = jerr("🔧 Технические работы. Загляните позже!", 503)
                else:
                    resp = await handler(request)
        except L.GameError as e:
            resp = jerr(str(e))
        except (ValueError, TypeError, KeyError):
            resp = jerr("Неверные данные запроса")
        except web.HTTPException:
            raise
        except Exception as e:
            log.exception("api error")
            resp = jerr("Внутренняя ошибка сервера", 500)
    else:
        resp = await handler(request)
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Init-Data"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return resp

def ok(**kw): return web.json_response({"ok": True, **kw})
async def body(r):
    try: return await r.json()
    except Exception: return {}

R = web.RouteTableDef()

@R.get("/api/me")
async def me(r):
    uid = r["uid"]
    snow = L.daily_login(uid)
    u = one("SELECT user_id,name,balance FROM users WHERE user_id=?", uid)
    return ok(user=u, is_admin=L.is_admin(uid), is_owner=bool(L.is_owner(uid)), maintenance=L.maintenance(),
              test_mode=C.TEST_MODE, topup_min=C.TOPUP_MIN, topup_max=C.TOPUP_MAX, withdraw_min=C.WITHDRAW_MIN, daily_snow=snow, event_active=L.event_active(), bet_min=C.BET_MIN, bet_max=C.BET_MAX)

@R.get("/api/catalog")
async def catalog(r):
    uid = r["uid"]
    cases = []
    for c in CASES.values():
        if c["event"] and not L.event_active(): continue
        cases.append(dict(id=c["id"], name=c["name"], price=c["price"], my_price=L.case_price(uid, c), emoji=c["emoji"],
                          color=c["color"], event=c["event"], cover=c["cover"],
                          table=[dict(gift=GIFTS[g], chance=round(p * 100, 3)) for g, p in c["table"]]))
    up = [g for g in GIFTS.values() if not g["id"].startswith("x_") and g["id"] not in ("a_aurora", "a_fireworks")]
    return ok(cases=cases, gifts=sorted(up, key=lambda g: g["price"]), drop_cap=C.CASE_DROP_CAP)

@R.post("/api/case/open")
async def case_open(r):
    b = await body(r); return ok(**L.open_case(r["uid"], b.get("case_id")), balance=L.balance(r["uid"]))

@R.get("/api/inventory")
async def inv(r): return ok(items=L.inventory(r["uid"]), balance=L.balance(r["uid"]))

@R.post("/api/inventory/sell")
async def sell(r):
    b = await body(r); ids = b.get("ids") or []
    if not ids: raise L.GameError("Ничего не выбрано")
    return ok(got=L.sell(r["uid"], ids), balance=L.balance(r["uid"]))

@R.post("/api/topup")
async def topup(r):
    import payments as P
    b = await body(r)
    link = await P.create_link(r.app["bot"], r["uid"], b.get("amount"))
    return ok(link=link)

@R.get("/api/withdraw")
async def wd_list(r):
    import payments as P
    return ok(items=P.my_withdrawals(r["uid"]), min=C.WITHDRAW_MIN)

@R.post("/api/withdraw")
async def wd_create(r):
    import payments as P
    b = await body(r); wid = P.create_withdraw(r["uid"], b.get("amount"))
    for aid in [C.ADMIN_ID] if C.ADMIN_ID else []:
        try:
            await r.app["bot"].send_message(aid, f"💸 Новая заявка на вывод #{wid}: {r['name']} ({r['uid']}) — {b.get('amount')} ⭐",
                                            reply_markup=P.kb_withdraw(wid))
        except Exception: pass
    return ok(id=wid, balance=L.balance(r["uid"]))

@R.get("/api/admin/withdrawals")
async def adm_wd(r):
    import payments as P
    require_admin(r); return ok(items=P.pending_withdrawals())

@R.post("/api/admin/withdrawals")
async def adm_wd_decide(r):
    import payments as P
    require_admin(r)
    if not L.is_owner(r["uid"]): raise L.GameError("Только владелец")
    b = await body(r); st, note = await P.decide(r.app["bot"], r["uid"], int(b.get("id")), bool(b.get("approve")))
    return ok(status=st, note=note)

@R.post("/api/upgrade")
async def upgrade(r):
    b = await body(r); return ok(**L.upgrade(r["uid"], b.get("inv_id"), b.get("target_id")))

@R.post("/api/contract")
async def contract(r):
    b = await body(r); return ok(**L.contract(r["uid"], b.get("ids") or []))

@R.post("/api/game/slots")
async def slots(r):
    b = await body(r); return ok(**L.slots(r["uid"], b.get("bet")))

@R.post("/api/game/plinko")
async def plinko(r):
    b = await body(r); return ok(**L.plinko(r["uid"], b.get("bet")))

@R.get("/api/game/mines")
async def mines_get(r): return ok(game=L.mines_state(r["uid"]))

@R.post("/api/game/mines/start")
async def mines_start(r):
    b = await body(r); return ok(**L.mines_start(r["uid"], b.get("bet"), b.get("mines", 3)))

@R.post("/api/game/mines/open")
async def mines_open(r):
    b = await body(r); return ok(**L.mines_open(r["uid"], b.get("cell")))

@R.post("/api/game/mines/cashout")
async def mines_cash(r): return ok(**L.mines_cashout(r["uid"]))

@R.get("/api/giveaways")
async def gws(r): return ok(items=L.list_giveaways(r["uid"]))

@R.post("/api/giveaways/create")
async def gw_create(r):
    b = await body(r)
    by_dev = bool(b.get("by_dev")) and L.is_admin(r["uid"])
    res = L.create_giveaway(r["uid"], b.get("prize_type"), b.get("ticket_price", 10), b.get("minutes", 60),
                            stars=b.get("stars", 0), inv_id=b.get("inv_id"), gift_id=b.get("gift_id"), by_dev=by_dev)
    return ok(**res, balance=L.balance(r["uid"]))

@R.post("/api/giveaways/join")
async def gw_join(r):
    b = await body(r); return ok(**L.buy_tickets(r["uid"], int(b.get("id", 0)), b.get("n", 1)), balance=L.balance(r["uid"]))

@R.get("/api/feed")
async def feed(r):
    since = int(r.query.get("since", 0) or 0)
    return ok(items=L.feed_since(since), best=L.best_today(), reindeer=L.reindeer_state(), balance=L.balance(r["uid"]))

@R.get("/api/top")
async def top(r): return ok(**L.top())

@R.get("/api/event")
async def event(r): return ok(**L.event_info(r["uid"]), top=L.event_top(), reindeer=L.reindeer_state())

@R.post("/api/event/house/level")
async def ev_level(r): L.house_level_up(r["uid"]); return ok(**L.event_info(r["uid"]))

@R.post("/api/event/house/buy")
async def ev_buy(r):
    b = await body(r); L.house_buy(r["uid"], b.get("key")); return ok(**L.event_info(r["uid"]))

@R.post("/api/event/shop/buy")
async def ev_shop(r):
    b = await body(r); g = L.shop_buy(r["uid"], b.get("gift_id")); return ok(gift=g, **L.event_info(r["uid"]))

@R.post("/api/event/wheel")
async def ev_wheel(r): res = L.wheel_spin(r["uid"]); return ok(**res, info=L.event_info(r["uid"]), balance=L.balance(r["uid"]))

@R.post("/api/event/reindeer")
async def ev_deer(r): return ok(**L.reindeer_catch(r["uid"]))

@R.get("/api/event/house/{uid}")
async def ev_house(r):
    uid = int(r.match_info["uid"])
    u = one("SELECT name FROM users WHERE user_id=?", uid)
    if not u: raise L.GameError("Игрок не найден")
    i = L.event_info(uid)
    return ok(name=u["name"], house_level=i["house_level"], house_name=i["house_name"], upgrades=i["upgrades"], earned=i["earned"])

# ---------- чат администрации ----------
def require_admin(r):
    if not L.is_admin(r["uid"]):
        raise web.HTTPNotFound()  # раздел скрыт полностью

def chat_add(c, uid, name, text, kind="msg"):
    c.execute("INSERT INTO admin_chat_messages(user_id,name,text,kind,created) VALUES(?,?,?,?,?)", (uid, name, text, kind, now()))

def run_chat_command(uid, name, text):
    """Команды: /выдать_звезды id сумма, /выдать_подарок id название, /баланс id, /статистика"""
    parts = text.split()
    cmd = parts[0].lower()
    try:
        if cmd in ("/выдать_звезды", "/выдать_звёзды"):
            tid, amount = int(parts[1]), int(parts[2])
            L.admin_give_stars(uid, tid, amount)
            return "log", f"✅ {name} выдал {amount} ⭐ игроку {tid}. Баланс: {L.balance(tid)} ⭐"
        if cmd == "/выдать_подарок":
            tid = int(parts[1]); g = L.admin_give_gift(uid, tid, " ".join(parts[2:]))
            return "log", f"🎁 {name} выдал «{g['name']}» ({g['price']} ⭐) игроку {tid}"
        if cmd == "/баланс":
            tid = int(parts[1]); u = one("SELECT name,balance FROM users WHERE user_id=?", tid)
            return "bot", (f"💰 {u['name']} ({tid}): {u['balance']} ⭐" if u else "Игрок не найден")
        if cmd == "/статистика":
            return "bot", L.stats_text()
        return "bot", "Команды: /выдать_звезды id сумма · /выдать_подарок id название · /баланс id · /статистика"
    except (IndexError, ValueError):
        return "bot", "⚠️ Неверный формат команды"
    except L.GameError as e:
        return "bot", f"⚠️ {e}"

@R.get("/api/admin/chat")
async def chat_get(r):
    require_admin(r)
    since = int(r.query.get("since", 0) or 0)
    return ok(items=all_("SELECT * FROM (SELECT * FROM admin_chat_messages WHERE id>? ORDER BY id DESC LIMIT 100) ORDER BY id", since))

@R.post("/api/admin/chat")
async def chat_post(r):
    require_admin(r)
    b = await body(r); text = str(b.get("text", "")).strip()[:1000]
    if not text: raise L.GameError("Пустое сообщение")
    uid, name = r["uid"], r["name"]
    with tx() as c: chat_add(c, uid, name, text)
    if text.startswith("/"):
        kind, reply = run_chat_command(uid, name, text)
        with tx() as c: chat_add(c, 0, "🤖 Ассистент", reply, kind)
    return ok()

@R.get("/api/admin/stats")
async def adm_stats(r):
    require_admin(r); return ok(**L.stats(), maintenance=L.maintenance())

@R.post("/api/admin/maintenance")
async def adm_maint(r):
    require_admin(r)
    if not L.is_owner(r["uid"]): raise L.GameError("Только владелец")
    b = await body(r); set_setting("maintenance", "1" if b.get("on") else "0")
    return ok(maintenance=L.maintenance())

@R.get("/health")
async def health(r): return web.json_response({"ok": True})

def make_app():
    app = web.Application(middlewares=[mw])
    app.add_routes(R)
    wd = os.path.join(os.path.dirname(__file__), "webapp")
    if C.SERVE_WEBAPP and os.path.isdir(wd):
        async def index(r): return web.FileResponse(os.path.join(wd, "index.html"))
        app.router.add_get("/", index)
        app.router.add_static("/", wd)
    return app
