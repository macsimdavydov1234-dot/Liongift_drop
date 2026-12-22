"""Точка входа: бот (polling) + aiohttp API/webapp в одном процессе."""
import asyncio, logging
from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
import config as C
import logic as L
from api import make_app
from bot import router, notify
from payments import router as pay_router
from catalog import GIFTS

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("main")

async def giveaway_loop(bot):
    while True:
        try:
            for g, w in L.finish_giveaways():
                prize = f"{g['prize_stars']} ⭐" if g["prize_type"] == "stars" else GIFTS[g["prize_gift_id"]]["name"]
                if w:
                    await notify(bot, w, f"🏆 Вы выиграли розыгрыш #{g['id']}: {prize}!")
                    if not g["by_dev"]: await notify(bot, g["creator_id"], f"Розыгрыш #{g['id']} завершён, приз вручён.")
                elif not g["by_dev"]:
                    await notify(bot, g["creator_id"], f"Розыгрыш #{g['id']} без участников — приз возвращён.")
        except Exception:
            log.exception("giveaway loop")
        await asyncio.sleep(10)

async def main():
    if not C.BOT_TOKEN: raise SystemExit("BOT_TOKEN не задан в .env")
    if not C.ADMIN_ID: log.warning("ADMIN_ID не задан — панель разработчика недоступна")
    bot = Bot(C.BOT_TOKEN, default=DefaultBotProperties(parse_mode="HTML"))
    dp = Dispatcher(); dp.include_router(pay_router); dp.include_router(router)
    app = make_app(); app["bot"] = bot
    runner = web.AppRunner(app); await runner.setup()
    await web.TCPSite(runner, C.HOST, C.PORT).start()
    log.info("API/webapp on http://%s:%s  TEST_MODE=%s", C.HOST, C.PORT, C.TEST_MODE)
    asyncio.create_task(giveaway_loop(bot))
    await bot.delete_webhook(drop_pending_updates=False)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
