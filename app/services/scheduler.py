from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from aiogram import Bot

from app.database import (
    close_question_no_answer_if_idle,
    get_int_setting,
    get_open_approved_questions,
    get_questions_for_redistribution,
    set_question_status,
    utc_now,
)
from app.services.workflow import distribute_question_to_students


async def process_scheduled_tasks(bot: Bot) -> None:
    """
    Run one iteration of background question lifecycle checks:
    1. Redistribute unanswered questions after `redistribution_hours`.
    2. Close questions after `wait_days` if no approved or pending answers exist.
    """
    now = utc_now()
    redistribution_hours = await get_int_setting("redistribution_hours", 24)
    wait_days = await get_int_setting("wait_days", 5)

    for row in await get_questions_for_redistribution():
        last_dist_raw = row.get("last_dist")
        if not last_dist_raw:
            continue
        try:
            last_dist_dt = datetime.fromisoformat(last_dist_raw)
        except ValueError:
            continue

        if now - last_dist_dt >= timedelta(hours=redistribution_hours):
            sent = await distribute_question_to_students(
                bot, row["id"], row["category"], row["text"], limit=3
            )
            if sent > 0:
                await set_question_status(row["id"], "Очікує відповіді")

    for row in await get_open_approved_questions():
        try:
            approved_dt = datetime.fromisoformat(row["approved_at"])
        except (TypeError, ValueError):
            continue

        if now - approved_dt < timedelta(days=wait_days):
            continue

        closed = await close_question_no_answer_if_idle(row["id"])
        if not closed:
            continue

        try:
            await bot.send_message(
                row["schoolkid_id"],
                f"На жаль, за п’ять днів ніхто зі студентів не відповів на запитання №{row['id']}. "
                "Очікування завершено. Ти можеш поставити нове запитання або переформулювати це.",
            )
        except Exception:
            pass


async def scheduler_loop(bot: Bot, interval_seconds: int = 60) -> None:
    """Periodic background loop for question redistribution and expiration."""
    while True:
        try:
            await process_scheduled_tasks(bot)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logging.exception("Scheduler iteration failed: %s", exc)
        await asyncio.sleep(interval_seconds)
