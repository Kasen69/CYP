import random
import aiosqlite
from aiogram import Bot

from config import ADMIN_IDS, DB_NAME, DEFAULT_RULES_DATA, DEFAULT_RULES_SCHOOLKID, DEFAULT_RULES_STUDENT
from database import get_moderator_ids, get_setting, utc_now
from keyboards.inline import (
    get_mod_answer_keyboard,
    get_mod_question_keyboard,
    get_student_question_keyboard,
)


async def get_rules_text(role: str | None) -> str:
    """Return formatted rules text + data processing notice from settings (ФВ-2.7, ФВ-6.6, Додаток А 9.4)."""
    rules_schoolkid = await get_setting("rules_schoolkid", DEFAULT_RULES_SCHOOLKID) or DEFAULT_RULES_SCHOOLKID
    rules_student = await get_setting("rules_student", DEFAULT_RULES_STUDENT) or DEFAULT_RULES_STUDENT
    rules_data = await get_setting("rules_data", DEFAULT_RULES_DATA) or DEFAULT_RULES_DATA

    if role == "schoolkid":
        return f"{rules_schoolkid}\n\n{rules_data}"
    if role == "student":
        return f"{rules_student}\n\n{rules_data}"
    if role == "admin":
        return f"{rules_schoolkid}\n\n{rules_student}\n\n{rules_data}"
    return f"{rules_schoolkid}\n\n{rules_data}"


async def notify_moderators_question(bot: Bot, q_id: int, category: str, text: str) -> None:
    """Send a pending question to all moderators and admins (ФВ-2.4, Додаток А 9.6)."""
    mod_ids = set(await get_moderator_ids())
    admin_ids = set(ADMIN_IDS)
    msg_text = f"🔎 Запитання на перевірку №{q_id}\nКатегорія: {category}\n\n{text}"

    for uid in mod_ids - admin_ids:
        try:
            await bot.send_message(
                uid,
                msg_text,
                reply_markup=get_mod_question_keyboard(q_id, include_clarify=True, include_report=True),
            )
        except Exception:
            pass

    for uid in admin_ids:
        try:
            await bot.send_message(
                uid,
                msg_text,
                reply_markup=get_mod_question_keyboard(q_id, include_clarify=False, include_report=False),
            )
        except Exception:
            pass


async def notify_moderators_answer(
    bot: Bot,
    ans_id: int,
    q_id: int,
    category: str,
    q_text: str,
    student_name: str,
    ans_text: str,
) -> None:
    """Send a pending answer to all moderators and admins (ФВ-3.5, Додаток А 9.6)."""
    mod_ids = set(await get_moderator_ids())
    admin_ids = set(ADMIN_IDS)
    msg_text = (
        f"🔎 Відповідь на перевірку\n"
        f"Запитання №{q_id} · {category}\n"
        f"{q_text}\n\n"
        f"Відповідь від {student_name}:\n"
        f"{ans_text}"
    )

    for uid in mod_ids - admin_ids:
        try:
            await bot.send_message(
                uid,
                msg_text,
                reply_markup=get_mod_answer_keyboard(ans_id, include_clarify=True, include_report=True),
            )
        except Exception:
            pass

    for uid in admin_ids:
        try:
            await bot.send_message(
                uid,
                msg_text,
                reply_markup=get_mod_answer_keyboard(ans_id, include_clarify=False, include_report=False),
            )
        except Exception:
            pass


async def distribute_question_to_students(
    bot: Bot, q_id: int, category: str, text: str, limit: int = 3
) -> int:
    """
    Send an approved question to up to `limit` random available students in the same category
    who have not yet received this question (ФВ-4.1, ФВ-4.2, ФВ-4.3).
    """
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            """
            SELECT user_id, categories FROM users
            WHERE role = 'student'
              AND is_blocked = 0
              AND student_name IS NOT NULL
              AND categories IS NOT NULL
              AND user_id NOT IN (
                  SELECT student_id FROM question_assignments WHERE question_id = ?
              )
            """,
            (q_id,),
        ) as cursor:
            candidates = await cursor.fetchall()

    matched_students = []
    for st_id, cats in candidates:
        if cats and category in [c.strip() for c in cats.split(",") if c.strip()]:
            matched_students.append(st_id)

    if not matched_students:
        return 0

    target_students = random.sample(matched_students, min(limit, len(matched_students)))
    now_iso = utc_now().isoformat()
    sent_count = 0

    async with aiosqlite.connect(DB_NAME) as db:
        for st_id in target_students:
            try:
                await bot.send_message(
                    st_id,
                    f"📨 Нове запитання №{q_id}\nКатегорія: {category}\n\n{text}",
                    reply_markup=get_student_question_keyboard(q_id),
                )
                await db.execute(
                    """
                    INSERT OR IGNORE INTO question_assignments (question_id, student_id, status, assigned_at)
                    VALUES (?, ?, 'sent', ?)
                    """,
                    (q_id, st_id, now_iso),
                )
                sent_count += 1
            except Exception:
                pass

        if sent_count > 0:
            await db.execute(
                """
                UPDATE questions
                SET last_distributed_at = ?,
                    status = CASE
                        WHEN status = 'Схвалено' THEN 'Передано студентам'
                        ELSE status
                    END
                WHERE id = ?
                """,
                (now_iso, q_id),
            )
        await db.commit()

    return sent_count


async def get_approved_answers_count(q_id: int) -> int:
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            """
            SELECT COUNT(*) FROM answers
            WHERE question_id = ? AND status IN ('Схвалена', 'Надіслана школяру')
            """,
            (q_id,),
        ) as cursor:
            row = await cursor.fetchone()
            return row[0] if row else 0
