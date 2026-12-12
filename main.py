import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import ErrorEvent

from config import BOT_TOKEN
from database import init_db
from handlers import admin, moderation, schoolkid, start, student
from middlewares import BlockedUserMiddleware
from services.scheduler import scheduler_loop

TECHNICAL_ERROR_TEXT = (
    "Щось пішло не так 😔 Спробуй ще раз трохи пізніше. "
    "Якщо помилка повториться, звернися до адміністрації проєкту."
)


async def on_error(event: ErrorEvent) -> None:
    """НФВ-8 / Додаток А 9.5: Коректна обробка технічних помилок із повідомленням користувачу."""
    logging.exception("Unhandled update error: %s", event.exception)
    update = event.update
    try:
        if update.message:
            await update.message.answer(TECHNICAL_ERROR_TEXT)
        elif update.callback_query:
            await update.callback_query.answer(TECHNICAL_ERROR_TEXT, show_alert=True)
    except Exception:
        pass


async def main() -> None:
    if not BOT_TOKEN:
        logging.error("Не вказано BOT_TOKEN у змінних середовища (.env)!")
        return

    await init_db()
    logging.info("База даних успішно ініціалізована.")

    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()

    # Middleware для перевірки блокування користувачів
    dp.message.middleware(BlockedUserMiddleware())
    dp.callback_query.middleware(BlockedUserMiddleware())

    # Глобальний обробник помилок
    dp.errors.register(on_error)

    # Підключаємо всі роутери (пріоритет: старт і загальні команди -> модерація -> адмін -> школяр -> студент)
    dp.include_router(start.router)
    dp.include_router(moderation.router)
    dp.include_router(admin.router)
    dp.include_router(schoolkid.router)
    dp.include_router(student.router)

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
        await bot.session.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, stream=sys.stdout)
    asyncio.run(main())
