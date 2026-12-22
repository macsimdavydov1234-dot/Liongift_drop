"""Пополнение через Telegram Stars (XTR), возвраты, заявки на вывод (выплата подарками Telegram)."""
import logging
from aiogram import Router, F, Bot
from aiogram.filters import Command
from aiogram.types import Message, PreCheckoutQuery, LabeledPrice, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
import config as C
import logic as L
from db import tx, one, all_, now

log = logging.getLogger("pay")
router = Router()

def check_amount(a):
    try: a = int(a)
    except Exception: raise L.GameError("Неверная сумма")
    if not C.TOPUP_MIN <= a <= C.TOPUP_MAX: raise L.GameError(f"Сумма от {C.TOPUP_MIN} до {C.TOPUP_MAX} ⭐")
    return a

async def create_link(bot: Bot, uid: int, amount: int) -> str:
    amount = check_amount(amount)
    return await bot.create_invoice_link(
        title=f"Пополнение {amount} ⭐", description=f"Зачисление {amount} звёзд на игровой баланс LionGift Drop",
        payload=f"topup:{uid}:{amount}", currency="XTR", prices=[LabeledPrice(label=f"{amount} ⭐", amount=amount)], provider_token="")

def parse_payload(p):
    try:
        k, uid, amount = p.split(":"); assert k == "topup"; return int(uid), int(amount)
    except Exception: return None

@router.message(Command("topup"))
async def cmd_topup(m: Message, bot: Bot):
    """/topup 500 — счёт прямо в чате."""
    try:
        amount = check_amount((m.text.split() + ["100"])[1])
    except L.GameError as e: return await m.answer(f"⚠️ {e}")
    L.ensure_user(m.from_user.id, m.from_user.full_name, m.from_user.username)
    await bot.send_invoice(m.chat.id, title=f"Пополнение {amount} ⭐", description="Зачисление на игровой баланс",
                           payload=f"topup:{m.from_user.id}:{amount}", currency="XTR",
                           prices=[LabeledPrice(label=f"{amount} ⭐", amount=amount)], provider_token="")

@router.pre_checkout_query()
async def pre_checkout(q: PreCheckoutQuery):
    p = parse_payload(q.invoice_payload)
    if not p or p[0] != q.from_user.id or p[1] != q.total_amount or q.currency != "XTR":
        return await q.answer(ok=False, error_message="Неверный счёт")
    if L.maintenance() and not L.is_admin(q.from_user.id):
        return await q.answer(ok=False, error_message="Технические работы, попробуйте позже")
    await q.answer(ok=True)

def credit_payment(uid, amount, charge_id, payload):
    """Идемпотентно: повторный charge_id не зачисляется дважды."""
    with tx() as c:
        if c.execute("SELECT 1 FROM payments WHERE charge_id=?", (charge_id,)).fetchone(): return False
        c.execute("INSERT INTO payments(charge_id,user_id,amount,payload,created) VALUES(?,?,?,?,?)", (charge_id, uid, amount, payload, now()))
        c.execute("INSERT OR IGNORE INTO users(user_id,name,balance,created,last_seen) VALUES(?,?,0,?,?)", (uid, f"id{uid}", now(), now()))
        L.change_balance(c, uid, amount, f"topup:{charge_id}")
    return True

@router.message(F.successful_payment)
async def paid(m: Message):
    sp = m.successful_payment
    uid = m.from_user.id
    if credit_payment(uid, sp.total_amount, sp.telegram_payment_charge_id, sp.invoice_payload):
        await m.answer(f"✅ Зачислено {sp.total_amount} ⭐. Баланс: {L.balance(uid)} ⭐")

@router.message(Command("refund"))
async def refund(m: Message, bot: Bot):
    if not L.is_owner(m.from_user.id): return await m.answer("⛔ Нет доступа")
    parts = m.text.split()
    if len(parts) < 2:
        rows = all_("SELECT * FROM payments WHERE refunded=0 ORDER BY created DESC LIMIT 10")
        return await m.answer("Использование: /refund charge_id\nПоследние платежи:\n" +
                              "\n".join(f"<code>{r['charge_id']}</code> — {r['user_id']} — {r['amount']} ⭐" for r in rows) or "—")
    p = one("SELECT * FROM payments WHERE charge_id=?", parts[1])
    if not p: return await m.answer("Платёж не найден")
    if p["refunded"]: return await m.answer("Уже возвращён")
    try:
        with tx() as c:  # сначала списываем с баланса (если хватает), потом возврат в Telegram
            L.change_balance(c, p["user_id"], -p["amount"], f"refund:{p['charge_id']}")
            c.execute("UPDATE payments SET refunded=1 WHERE charge_id=?", (p["charge_id"],))
            L.admin_log(c, m.from_user.id, "refund", p["charge_id"])
    except L.GameError:
        return await m.answer("⚠️ У игрока на балансе меньше суммы платежа — возврат не выполнен")
    try:
        await bot.refund_star_payment(user_id=p["user_id"], telegram_payment_charge_id=p["charge_id"])
    except Exception as e:
        with tx() as c:  # откат списания
            L.change_balance(c, p["user_id"], p["amount"], f"refund_fail:{p['charge_id']}")
            c.execute("UPDATE payments SET refunded=0 WHERE charge_id=?", (p["charge_id"],))
        return await m.answer(f"⚠️ Telegram отказал: {e}")
    await m.answer(f"↩️ Возвращено {p['amount']} ⭐ игроку {p['user_id']}")

# ---------- вывод ----------
def create_withdraw(uid, amount):
    amount = int(amount)
    if amount < C.WITHDRAW_MIN: raise L.GameError(f"Минимум для вывода {C.WITHDRAW_MIN} ⭐")
    with tx() as c:
        if c.execute("SELECT 1 FROM withdrawals WHERE user_id=? AND status='pending'", (uid,)).fetchone():
            raise L.GameError("У вас уже есть заявка в обработке")
        L.change_balance(c, uid, -amount, "withdraw:freeze")
        cur = c.execute("INSERT INTO withdrawals(user_id,amount,created) VALUES(?,?,?)", (uid, amount, now()))
    return cur.lastrowid

def my_withdrawals(uid):
    return all_("SELECT * FROM withdrawals WHERE user_id=? ORDER BY id DESC LIMIT 10", uid)

def pending_withdrawals():
    return all_("SELECT w.*, u.name FROM withdrawals w LEFT JOIN users u ON u.user_id=w.user_id WHERE status='pending' ORDER BY id")

async def payout_gifts(bot: Bot, uid, amount):
    """Пытается выплатить подарками Telegram на сумму ≈ amount (жадно, не больше 20 подарков)."""
    gifts = (await bot.get_available_gifts()).gifts
    gifts = sorted([g for g in gifts if g.star_count <= amount and not getattr(g, "remaining_count", None) == 0],
                   key=lambda g: -g.star_count)
    left, sent = amount, []
    for g in gifts:
        while left >= g.star_count and len(sent) < 20:
            await bot.send_gift(user_id=uid, gift_id=g.id, text="Вывод из LionGift Drop 🦁")
            left -= g.star_count; sent.append(g.star_count)
    return sent, left

async def decide(bot: Bot, admin_id, wid, approve: bool):
    w = one("SELECT * FROM withdrawals WHERE id=?", wid)
    if not w or w["status"] != "pending": raise L.GameError("Заявка уже обработана")
    with tx() as c:  # бронируем статус, чтобы не обработать дважды
        cur = c.execute("UPDATE withdrawals SET status='processing' WHERE id=? AND status='pending'", (wid,))
        if cur.rowcount != 1: raise L.GameError("Заявка уже обработана")
    if not approve:
        with tx() as c:
            L.change_balance(c, w["user_id"], w["amount"], f"withdraw:{wid}:reject")
            c.execute("UPDATE withdrawals SET status='rejected', decided=? WHERE id=?", (now(), wid))
            L.admin_log(c, admin_id, "withdraw_reject", str(wid))
        return "rejected", "Заявка отклонена, звёзды возвращены на баланс"
    try:
        sent, left = await payout_gifts(bot, w["user_id"], w["amount"])
    except Exception as e:
        sent, left, err = [], w["amount"], str(e)
    else:
        err = ""
    status = "paid" if sent and left == 0 else ("partial" if sent else "manual")
    note = f"подарки: {sent}, остаток {left}" + (f", ошибка: {err}" if err else "")
    with tx() as c:
        c.execute("UPDATE withdrawals SET status=?, note=?, decided=? WHERE id=?", (status, note, now(), wid))
        L.admin_log(c, admin_id, "withdraw_" + status, f"{wid} {note}")
    return status, note

def kb_withdraw(wid):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Одобрить", callback_data=f"w:ok:{wid}"),
                                                  InlineKeyboardButton(text="❌ Отклонить", callback_data=f"w:no:{wid}")]])

@router.callback_query(F.data == "a:wd")
async def list_wd(q: CallbackQuery):
    if not L.is_owner(q.from_user.id): return await q.answer("Только владелец", show_alert=True)
    rows = pending_withdrawals()
    if not rows: await q.message.answer("Заявок на вывод нет")
    for r in rows:
        await q.message.answer(f"💸 Заявка #{r['id']}: {r['name']} ({r['user_id']}) — {r['amount']} ⭐", reply_markup=kb_withdraw(r["id"]))
    await q.answer()

@router.callback_query(F.data.startswith("w:"))
async def wd_cb(q: CallbackQuery, bot: Bot):
    if not L.is_owner(q.from_user.id): return await q.answer("Только владелец", show_alert=True)
    _, act, wid = q.data.split(":")
    try:
        status, note = await decide(bot, q.from_user.id, int(wid), act == "ok")
    except L.GameError as e: return await q.answer(str(e), show_alert=True)
    await q.message.edit_text(q.message.text + f"\n→ {status}: {note}")
    w = one("SELECT * FROM withdrawals WHERE id=?", int(wid))
    msg = {"rejected": "❌ Заявка на вывод отклонена, звёзды возвращены.", "paid": "✅ Вывод выполнен подарками Telegram!",
           "partial": "✅ Вывод частично выполнен подарками, остаток будет выплачен вручную.",
           "manual": "⏳ Заявка одобрена, выплата будет произведена вручную."}[status]
    try: await bot.send_message(w["user_id"], msg)
    except Exception: pass
    await q.answer()
