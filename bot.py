"""aiogram 3: /start, /admin и панель разработчика (inline-кнопки + FSM)."""
import logging
from aiogram import Router, F, Bot
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import StatesGroup, State
from aiogram.types import (Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo)
import config as C
import logic as L
from catalog import GIFTS
from db import set_setting, tx
from api import chat_add

log = logging.getLogger("bot")
router = Router()

class S(StatesGroup):
    stars = State(); gift = State(); giveaway = State(); grant = State(); revoke = State()

def kb_app():
    if not C.WEBAPP_URL.startswith("https://"): return None
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🎮 Открыть LionGift Drop", web_app=WebAppInfo(url=C.WEBAPP_URL))]])

def kb_admin(owner: bool):
    rows = [[InlineKeyboardButton(text="💰 Выдать звёзды", callback_data="a:stars"),
             InlineKeyboardButton(text="🎁 Выдать подарок", callback_data="a:gift")],
            [InlineKeyboardButton(text="📊 Статистика", callback_data="a:stats")]]
    if owner:
        rows += [[InlineKeyboardButton(text="🎉 Розыгрыш от разработчика", callback_data="a:gw")],
                 [InlineKeyboardButton(text="👑 Выдать админку", callback_data="a:grant"),
                  InlineKeyboardButton(text="❌ Снять админку", callback_data="a:revoke")],
                 [InlineKeyboardButton(text="💸 Заявки на вывод", callback_data="a:wd")],
                 [InlineKeyboardButton(text=("🔧 Обслуживание: ВКЛ" if L.maintenance() else "🔧 Обслуживание: ВЫКЛ"), callback_data="a:maint")]]
    return InlineKeyboardMarkup(inline_keyboard=rows)

def uname(u): return (u.first_name + " " + (u.last_name or "")).strip()

@router.message(CommandStart())
async def start(m: Message):
    log.info("START from id=%s name=%s @%s", m.from_user.id, uname(m.from_user), m.from_user.username)
    L.ensure_user(m.from_user.id, uname(m.from_user), m.from_user.username)
    if L.maintenance() and not L.is_admin(m.from_user.id):
        return await m.answer("🔧 Идут технические работы. Загляните чуть позже!")
    await m.answer("🦁 <b>LionGift Drop</b> — кейсы, апгрейды, контракты, мини-игры и зимний ивент ❄️\n"
                   f"Ваш баланс: <b>{L.balance(m.from_user.id)} ⭐</b>\nНажмите кнопку, чтобы открыть Mini App.",
                   reply_markup=kb_app())

@router.message(Command("id"))
async def myid(m: Message): await m.answer(f"Ваш ID: <code>{m.from_user.id}</code>")

@router.message(Command("admin"))
async def admin(m: Message, state: FSMContext):
    await state.clear()
    if not L.is_admin(m.from_user.id): return await m.answer("⛔ Нет доступа")
    owner = bool(L.is_owner(m.from_user.id))
    await m.answer("🛠 Панель " + ("разработчика" if owner else "администратора"), reply_markup=kb_admin(owner))

PROMPTS = {"stars": (S.stars, "Введите: <code>user_id сумма</code>"),
           "gift": (S.gift, "Введите: <code>user_id название_подарка</code>\nНапример: <code>123 Корона</code>"),
           "gw": (S.giveaway, "Введите: <code>приз цена_билета минуты</code>\nПриз — число звёзд или название подарка.\n"
                              "Например: <code>5000 10 60</code> или <code>Корона 50 1440</code>"),
           "grant": (S.grant, "Введите user_id нового админа"), "revoke": (S.revoke, "Введите user_id для снятия админки")}

@router.callback_query(F.data.startswith("a:") & (F.data != "a:wd"))
async def admin_cb(q: CallbackQuery, state: FSMContext):
    uid = q.from_user.id; act = q.data[2:]
    if not L.is_admin(uid): return await q.answer("Нет доступа", show_alert=True)
    owner = bool(L.is_owner(uid))
    if act in ("gw", "grant", "revoke", "maint") and not owner: return await q.answer("Только владелец", show_alert=True)
    if act == "stats":
        await q.message.answer(L.stats_text())
    elif act == "maint":
        on = not L.maintenance(); set_setting("maintenance", "1" if on else "0")
        with tx() as c: L.admin_log(c, uid, "maintenance", str(on))
        await q.message.edit_reply_markup(reply_markup=kb_admin(True))
        await q.message.answer("🔧 Режим обслуживания " + ("ВКЛЮЧЁН" if on else "ВЫКЛЮЧЕН"))
    else:
        st, text = PROMPTS[act]; await state.set_state(st); await q.message.answer(text + "\n/cancel — отмена")
    await q.answer()

@router.message(Command("cancel"))
async def cancel(m: Message, state: FSMContext):
    await state.clear(); await m.answer("Отменено")

async def _log_chat(uid, text):
    with tx() as c: chat_add(c, 0, "🤖 Ассистент", text, "log")

@router.message(S.stars)
async def st_stars(m: Message, state: FSMContext, bot: Bot):
    if not L.is_admin(m.from_user.id): return await state.clear()
    try:
        tid, amount = m.text.split()[:2]; tid, amount = int(tid), int(amount)
        L.admin_give_stars(m.from_user.id, tid, amount)
    except (ValueError, AttributeError): return await m.answer("Формат: user_id сумма")
    except L.GameError as e: return await m.answer(f"⚠️ {e}")
    await state.clear()
    await m.answer(f"✅ Выдано {amount} ⭐ игроку {tid}. Баланс: {L.balance(tid)} ⭐")
    await _log_chat(m.from_user.id, f"✅ {uname(m.from_user)} выдал {amount} ⭐ игроку {tid} (через бота)")
    await notify(bot, tid, f"🎉 Вам начислено {amount} ⭐ от администрации!")

@router.message(S.gift)
async def st_gift(m: Message, state: FSMContext, bot: Bot):
    if not L.is_admin(m.from_user.id): return await state.clear()
    try:
        p = m.text.split(maxsplit=1); tid = int(p[0]); g = L.admin_give_gift(m.from_user.id, tid, p[1])
    except (ValueError, IndexError, AttributeError): return await m.answer("Формат: user_id название")
    except L.GameError as e: return await m.answer(f"⚠️ {e}")
    await state.clear()
    await m.answer(f"🎁 Выдан «{g['name']}» игроку {tid}")
    await _log_chat(m.from_user.id, f"🎁 {uname(m.from_user)} выдал «{g['name']}» игроку {tid} (через бота)")
    await notify(bot, tid, f"🎁 Вам подарок от администрации: {g['emoji']} {g['name']}!")

@router.message(S.giveaway)
async def st_gw(m: Message, state: FSMContext):
    if not L.is_owner(m.from_user.id): return await state.clear()
    try:
        p = m.text.split(); minutes = int(p[-1]); price = int(p[-2]); prize = " ".join(p[:-2])
        if prize.isdigit():
            res = L.create_giveaway(m.from_user.id, "stars", price, minutes, stars=int(prize), by_dev=True)
        else:
            from catalog import gift_by_name
            g = gift_by_name(prize)
            if not g: return await m.answer("Подарок не найден")
            res = L.create_giveaway(m.from_user.id, "gift", price, minutes, gift_id=g["id"], by_dev=True)
    except (ValueError, IndexError, AttributeError): return await m.answer("Формат: приз цена_билета минуты")
    except L.GameError as e: return await m.answer(f"⚠️ {e}")
    await state.clear()
    with tx() as c: L.admin_log(c, m.from_user.id, "dev_giveaway", str(res["id"]))
    await m.answer(f"🎉 Розыгрыш #{res['id']} создан!")

@router.message(S.grant)
@router.message(S.revoke)
async def st_grant(m: Message, state: FSMContext, bot: Bot):
    if not L.is_owner(m.from_user.id): return await state.clear()
    on = (await state.get_state()) == S.grant.state
    try: tid = int(m.text.strip())
    except (ValueError, AttributeError): return await m.answer("Нужен числовой user_id")
    L.admin_set(m.from_user.id, tid, on); await state.clear()
    await m.answer(("👑 Админка выдана " if on else "❌ Админка снята у ") + str(tid))
    await _log_chat(m.from_user.id, ("👑 Выдана админка " if on else "❌ Снята админка у ") + str(tid))
    if on: await notify(bot, tid, "👑 Вам выдана админка! Команда /admin и раздел «Админ-чат» в Mini App.")

async def notify(bot: Bot, uid: int, text: str):
    try: await bot.send_message(uid, text)
    except Exception as e: log.warning("notify %s failed: %s", uid, e)
