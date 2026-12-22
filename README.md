# 🦁 LionGift Drop — Telegram-бот + Mini App

Python (aiogram 3 + aiohttp) + SQLite, фронтенд — чистый HTML/CSS/JS в `webapp/`. Бот и API работают в одном процессе (`main.py`); тот же сервер раздаёт `webapp/`.

## Локальный запуск
```bash
uv venv .venv && uv pip install -p .venv -r requirements.txt
cp .env.example .env   # BOT_TOKEN, ADMIN_ID, WEBAPP_URL
.venv/bin/python main.py          # API + webapp на :8080, бот — polling
.venv/bin/python tests/api_test.py   # автотест API (подписанный initData)
```
Mini App требует HTTPS. Для локальной отладки: `cloudflared tunnel --url http://localhost:8080` или `ngrok http 8080`, полученный адрес → `WEBAPP_URL`.

Ключи `.env`: `BOT_TOKEN`, `ADMIN_ID` (владелец), `WEBAPP_URL`, `TEST_MODE=1` (стартовый баланс 10 000 ⭐), `EVENT_START/EVENT_END`, `BET_MIN/BET_MAX`, `TOPUP_MIN/MAX`, `WITHDRAW_MIN`.

## Фронтенд на GitHub Pages
1. Создайте репозиторий, загрузите содержимое `webapp/` в корень (или в `/docs`).
2. Settings → Pages → Deploy from branch → `main` / root. Адрес: `https://<user>.github.io/<repo>/`.
3. В `webapp/config.js` укажите `window.API_BASE = "https://адрес-вашего-backend"` (CORS уже открыт).
4. В `.env` backend: `WEBAPP_URL=https://<user>.github.io/<repo>/`.
5. @BotFather → `/mybots` → бот → Bot Settings → Menu Button → вставьте URL (или `/newapp` для прямой ссылки t.me/bot/app).

## Бесплатный хостинг backend (чтобы работало без вашего ПК)
- **Render.com**: New → Web Service из репозитория, Build `pip install -r requirements.txt`, Start `python main.py`, переменные из `.env`, `PORT` Render задаёт сам. На бесплатном плане сервис засыпает — разбудите UptimeRobot-пингом `/health`; диск эфемерный → SQLite стирается при деплое (подключите Disk на платном плане или перенесите БД).
- **Railway.app**: Deploy from GitHub, Variables, добавьте Volume и `DB_PATH=/data/data.db`.
- **PythonAnywhere**: долгоживущий процесс — только на платном (Always-on task); на бесплатном можно держать лишь фронтенд.
- **Fly.io** (free allowance): `fly launch`, volume для SQLite.
Если backend сам раздаёт `webapp/` (по умолчанию), GitHub Pages не нужен: `WEBAPP_URL=https://<backend>/`.

## Платежи Telegram Stars
- «Пополнить» → сумма → `createInvoiceLink` (валюта XTR, пустой provider_token) → `Telegram.WebApp.openInvoice`; также `/topup 500` в чате.
- `pre_checkout_query` проверяет payload; `successful_payment` зачисляет 1:1, `telegram_payment_charge_id` хранится в `payments` (идемпотентно).
- `/refund <charge_id>` (владелец) — `refundStarPayment`, сумма списывается с баланса игрока.
- **Звёзды поступают на баланс бота.** Владелец выводит их через @BotFather → Bot → Payments/Balance (Fragment, в TON) после периода удержания Telegram (~21 день).
- Вывод: игрок создаёт заявку (≥ WITHDRAW_MIN, звёзды замораживаются); владелец одобряет/отклоняет в /admin → «💸 Заявки на вывод» или в админ-чате Mini App. Одобрение пытается выплатить подарками Telegram (`getAvailableGifts` + `sendGift` из баланса бота); если не вышло — статус `manual` (выплатить вручную).

## Команды
Бот: `/start`, `/admin` (💰 звёзды, 🎁 подарок, 🎉 розыгрыш разработчика, 👑 выдать/снять админку, 📊 статистика, 🔧 обслуживание, 💸 выводы), `/topup`, `/refund`, `/id`, `/cancel`.
Админ-чат Mini App: `/выдать_звезды id сумма`, `/выдать_подарок id название`, `/баланс id`, `/статистика`.

## Чек-лист перед запуском
- [ ] `ADMIN_ID` верный, `/admin` у других → «Нет доступа»
- [ ] `TEST_MODE=0` (стартовый баланс 0), удалить тестовую `data.db`
- [ ] `WEBAPP_URL` https, кнопка меню открывает приложение
- [ ] `tests/api_test.py` — 0 FAIL
- [ ] Кейсы: в таблицах шансов нет предметов > 80 000 ⭐
- [ ] Апгрейд / контракт / продажа / слоты / plinko / mines — баланс меняется корректно, лимиты ставок работают
- [ ] Розыгрыш: комиссия 5%, победитель в ленте, возврат при 0 участников
- [ ] Лента дропов и админ-чат обновляются (polling 2 с); админ-чат не виден игроку
- [ ] Выдача/снятие админки сразу открывает/закрывает чат (≤10 с)
- [ ] Ивент: даты, снежинки, домик, лавка, Санта-рулетка, олень, предупреждение о сгорании
- [ ] Режим обслуживания блокирует игроков, админы проходят
- [ ] Тестовый платёж Stars зачислился, `/refund` работает; вывод одобряется
- [ ] Резервная копия `data.db`
