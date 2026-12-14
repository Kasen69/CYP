from __future__ import annotations

import random
from aiogram import Bot

from app import config
from app.database import (
    get_eligible_student_ids,
    get_moderator_ids,
    get_setting,
    record_question_assignments,
)
from app.keyboards.inline import (
    get_mod_answer_keyboard,
    get_mod_question_keyboard,
    get_student_question_keyboard,
)
from app.texts import (
    DEFAULT_RULES_DATA,
    DEFAULT_RULES_SCHOOLKID,
    DEFAULT_RULES_STUDENT,
)


async def get_rules_text(role: str | None) -> str:
    """Build role-specific rules text combined with the data processing notice."""
    rules_schoolkid = (
        await get_setting("rules_schoolkid", DEFAULT_RULES_SCHOOLKID) or DEFAULT_RULES_SCHOOLKID
    )
    rules_student = (
        await get_setting("rules_student", DEFAULT_RULES_STUDENT) or DEFAULT_RULES_STUDENT
    )
    rules_data = await get_setting("rules_data", DEFAULT_RULES_DATA) or DEFAULT_RULES_DATA

    if role == "schoolkid":
        return f"{rules_schoolkid}\n\n{rules_data}"
    if role == "student":
        return f"{rules_student}\n\n{rules_data}"
    if role == "admin":
        return f"{rules_schoolkid}\n\n{rules_student}\n\n{rules_data}"
    return f"{rules_schoolkid}\n\n{rules_data}"


async def _broadcast_to_reviewers(
    bot: Bot,
    text: str,
    mod_markup,
    admin_markup,
) -> None:
    mod_ids = set(await get_moderator_ids())
    admin_ids = set(config.ADMIN_IDS)

    for uid in mod_ids - admin_ids:
        try:
            await bot.send_message(uid, text, reply_markup=mod_markup)
        except Exception:
            pass

    for uid in admin_ids:
        try:
            await bot.send_message(uid, text, reply_markup=admin_markup)
        except Exception:
            pass


async def notify_moderators_question(bot: Bot, q_id: int, category: str, text: str) -> None:
    """Dispatch a new pending question to moderators and admins."""
    msg_text = f"🔎 Запитання на перевірку №{q_id}\nКатегорія: {category}\n\n{text}"
    await _broadcast_to_reviewers(
        bot,
        msg_text,
        get_mod_question_keyboard(q_id, include_clarify=True, include_report=True),
        get_mod_question_keyboard(q_id, include_clarify=False, include_report=False),
    )


async def notify_moderators_answer(
    bot: Bot,
    ans_id: int,
    q_id: int,
    category: str,
    q_text: str,
    student_name: str,
    ans_text: str,
) -> None:
    """Dispatch a new pending student answer to moderators and admins."""
    msg_text = (
        f"🔎 Відповідь на перевірку\n"
        f"Запитання №{q_id} · {category}\n"
        f"{q_text}\n\n"
        f"Відповідь від {student_name}:\n"
        f"{ans_text}"
    )
    await _broadcast_to_reviewers(
        bot,
        msg_text,
        get_mod_answer_keyboard(ans_id, include_clarify=True, include_report=True),
        get_mod_answer_keyboard(ans_id, include_clarify=False, include_report=False),
    )


async def distribute_question_to_students(
    bot: Bot, q_id: int, category: str, text: str, limit: int = 3
) -> int:
    """Send an approved question to up to `limit` eligible students in the same category."""
    matched_students = await get_eligible_student_ids(q_id, category)
    if not matched_students:
        return 0

    target_students = random.sample(matched_students, min(limit, len(matched_students)))
    delivered_ids: list[int] = []

    for st_id in target_students:
        try:
            await bot.send_message(
                st_id,
                f"📨 Нове запитання №{q_id}\nКатегорія: {category}\n\n{text}",
                reply_markup=get_student_question_keyboard(q_id),
            )
            delivered_ids.append(st_id)
        except Exception:
            pass

    await record_question_assignments(q_id, delivered_ids)
    return len(delivered_ids)
