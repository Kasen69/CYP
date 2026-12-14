from __future__ import annotations

import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import ErrorEvent

from app.config import ADMIN_IDS, BOT_TOKEN, DB_NAME, PORT
from app.database import init_db
from app.handlers import admin, moderation, schoolkid, start, student
from app.middlewares import BlockedUserMiddleware
from app.services import scheduler_loop, start_healthcheck_server
from app.texts import TECHNICAL_ERROR_TEXT


async def on_error(event: ErrorEvent) -> None:
    """Global error handler notifying the user on unexpected exceptions."""
    logging.exception("Unhandled update error: %s", event.exception)
    update = event.update
    try:
        if update.message:
            await update.message.answer(TECHNICAL_ERROR_TEXT)
        elif update.callback_query:
            await update.callback_query.answer(TECHNICAL_ERROR_TEXT, show_alert=True)
    except Exception:
        pass


def build_dispatcher() -> Dispatcher:
    """Create and wire the Aiogram Dispatcher with middlewares and routers."""
    dp = Dispatcher()
    dp.message.middleware(BlockedUserMiddleware())
    dp.callback_query.middleware(BlockedUserMiddleware())
    dp.errors.register(on_error)

    dp.include_router(start.router)
    dp.include_router(moderation.router)
    dp.include_router(admin.router)
    dp.include_router(schoolkid.router)
    dp.include_router(student.router)
    return dp


async def main() -> None:
    if not BOT_TOKEN:
        logging.error("Не вказано BOT_TOKEN у змінних середовища!")
        return

    if not ADMIN_IDS:
        logging.warning("ADMIN_IDS порожній! Додайте Telegram ID адміністратора у змінні середовища.")
    else:
        logging.info("Адміністратори завантажені (%s ID).", len(ADMIN_IDS))

    await init_db()
    logging.info("База даних успішно ініціалізована (%s).", DB_NAME)

    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = build_dispatcher()

    health_server = await start_healthcheck_server(PORT) if PORT else None
    scheduler_task = asyncio.create_task(scheduler_loop(bot, interval_seconds=60))
    logging.info("Бот запущено успішно!")
    try:
        await dp.start_polling(bot)
    finally:
        scheduler_task.cancel()
        try:
            await scheduler_task
        except asyncio.CancelledError:
            pass
        if health_server is not None:
            health_server.close()
            await health_server.wait_closed()
        await bot.session.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, stream=sys.stdout)
    asyncio.run(main())
