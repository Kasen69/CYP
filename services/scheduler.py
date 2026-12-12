import asyncio
import logging
from datetime import datetime, timedelta
import aiosqlite
from aiogram import Bot

from config import DB_NAME
from database import get_int_setting, utc_now
from services.workflow import distribute_question_to_students


async def process_scheduled_tasks(bot: Bot) -> None:
    """
    Run one iteration of background question lifecycle checks:
    1. ФВ-4.3: Redistribute open questions with no active answer after `redistribution_hours`.
    2. ФВ-4.4: Close questions after `wait_days` (default 5 days) if no approved answer and none pending moderation.
    """
    now = utc_now()
    redistribution_hours = await get_int_setting("redistribution_hours", 24)
    wait_days = await get_int_setting("wait_days", 5)

    # 1. ФВ-4.3: Перерозподіл іншим студентам
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            """
            SELECT q.id, q.category, q.text, COALESCE(q.last_distributed_at, q.approved_at)
            FROM questions q
            WHERE q.status IN ('Схвалено', 'Передано студентам', 'Очікує відповіді')
              AND q.approved_at IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM answers a
                  WHERE a.question_id = q.id AND a.status != 'Відхилена'
              )
            """
        ) as cursor:
            to_redistribute = await cursor.fetchall()

    for q_id, category, text, last_dist_raw in to_redistribute:
        if not last_dist_raw:
            continue
        try:
            last_dist_dt = datetime.fromisoformat(last_dist_raw)
        except ValueError:
            continue

        if now - last_dist_dt >= timedelta(hours=redistribution_hours):
            sent = await distribute_question_to_students(bot, q_id, category, text, limit=3)
            if sent > 0:
                async with aiosqlite.connect(DB_NAME) as db:
                    await db.execute(
                        "UPDATE questions SET status = 'Очікує відповіді' WHERE id = ? AND status = 'Передано студентам'",
                        (q_id,),
                    )
                    await db.commit()

    # 2. ФВ-4.4: Завершення очікування через wait_days (за замовчуванням 5 днів)
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            """
            SELECT id, schoolkid_id, approved_at
            FROM questions
            WHERE status IN ('Схвалено', 'Передано студентам', 'Очікує відповіді')
              AND approved_at IS NOT NULL
            """
        ) as cursor:
            open_questions = await cursor.fetchall()

    for q_id, schoolkid_id, approved_raw in open_questions:
        try:
            approved_dt = datetime.fromisoformat(approved_raw)
        except (TypeError, ValueError):
            continue

        if now - approved_dt < timedelta(days=wait_days):
            continue

        async with aiosqlite.connect(DB_NAME) as db:
            # Перевіряємо чи є схвалені відповіді або відповіді, що ще на модерації
            async with db.execute(
                """
                SELECT COUNT(*) FROM answers
                WHERE question_id = ?
                  AND status IN ('Очікує перевірки', 'Потребує уточнення', 'Схвалена', 'Надіслана школяру')
                """,
                (q_id,),
            ) as c:
                active_answers = (await c.fetchone())[0]

            if active_answers > 0:
                # Не закриваємо, доки відповідь на модерації або вже схвалена (ФВ-4.4)
                continue

            await db.execute(
                "UPDATE questions SET status = 'Завершено без відповіді' WHERE id = ?",
                (q_id,),
            )
            await db.commit()

        try:
            await bot.send_message(
                schoolkid_id,
                f"На жаль, за п’ять днів ніхто зі студентів не відповів на запитання №{q_id}. "
                "Очікування завершено. Ти можеш поставити нове запитання або переформулювати це.",
            )
        except Exception:
            pass


async def scheduler_loop(bot: Bot, interval_seconds: int = 60) -> None:
    """Periodic background loop for redistribution and question expiration."""
    while True:
        try:
            await process_scheduled_tasks(bot)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logging.exception("Scheduler iteration failed: %s", exc)
        await asyncio.sleep(interval_seconds)
