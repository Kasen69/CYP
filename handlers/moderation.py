from datetime import datetime, timedelta
import aiosqlite
from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.base import StorageKey
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import ADMIN_IDS, DB_NAME
from database import (
    create_violation_report,
    get_effective_role,
    get_int_setting,
    log_moderation_action,
    utc_now,
)
from handlers.schoolkid import SchoolkidState
from handlers.student import OPEN_QUESTION_STATUSES, StudentState
from keyboards.inline import get_mod_answer_keyboard, get_mod_question_keyboard
from services.workflow import distribute_question_to_students, get_approved_answers_count

router = Router()


class ModState(StatesGroup):
    waiting_for_mod_comment = State()
    waiting_for_violation_reason = State()


async def _is_mod_or_admin(user_id: int) -> str | None:
    role = await get_effective_role(user_id)
    if role in ("moderator", "admin"):
        return role
    return None


@router.message(F.text == "Запитання на перевірку", StateFilter("*"))
async def list_pending_questions(message: Message, state: FSMContext) -> None:
    await state.clear()
    role = await _is_mod_or_admin(message.from_user.id)
    if not role:
        await message.answer("Доступ заборонено.")
        return

    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT id, category, text FROM questions WHERE status = 'Очікує перевірки' ORDER BY id ASC LIMIT 10"
        ) as cursor:
            rows = await cursor.fetchall()

    include_extra = role == "moderator"
    if not rows:
        extra_kb = None
        if role == "admin":
            extra_kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="📊 Статуси запитань", callback_data="view_q_statuses_0")]
                ]
            )
        await message.answer("Немає запитань, що очікують перевірки ✅", reply_markup=extra_kb)
        return

    for q_id, category, text in rows:
        await message.answer(
            f"🔎 Запитання на перевірку №{q_id}\nКатегорія: {category}\n\n{text}",
            reply_markup=get_mod_question_keyboard(
                q_id, include_clarify=include_extra, include_report=include_extra
            ),
        )

    if role == "admin":
        await message.answer(
            "Перегляд статусів запитань:",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="📊 Статуси запитань", callback_data="view_q_statuses_0")]
                ]
            ),
        )


@router.message(F.text == "Відповіді на перевірку", StateFilter("*"))
async def list_pending_answers(message: Message, state: FSMContext) -> None:
    await state.clear()
    role = await _is_mod_or_admin(message.from_user.id)
    if not role:
        await message.answer("Доступ заборонено.")
        return

    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            """
            SELECT a.id, a.question_id, q.category, q.text, COALESCE(u.student_name, 'Студент'), a.text
            FROM answers a
            JOIN questions q ON q.id = a.question_id
            LEFT JOIN users u ON u.user_id = a.student_id
            WHERE a.status = 'Очікує перевірки'
            ORDER BY a.id ASC
            LIMIT 10
            """
        ) as cursor:
            rows = await cursor.fetchall()

    if not rows:
        await message.answer("Немає відповідей, що очікують перевірки ✅")
        return

    include_extra = role == "moderator"
    for ans_id, q_id, category, q_text, st_name, ans_text in rows:
        await message.answer(
            f"🔎 Відповідь на перевірку\n"
            f"Запитання №{q_id} · {category}\n"
            f"{q_text}\n\n"
            f"Відповідь від {st_name}:\n"
            f"{ans_text}",
            reply_markup=get_mod_answer_keyboard(
                ans_id, include_clarify=include_extra, include_report=include_extra
            ),
        )


async def _build_statuses_view(page: int = 0) -> tuple[str, InlineKeyboardMarkup]:
    page_size = 10
    offset = page * page_size
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT COUNT(*) FROM questions") as c:
            total = (await c.fetchone())[0]
        async with db.execute(
            """
            SELECT q.id, q.category, q.status,
                   (SELECT COUNT(*) FROM answers a WHERE a.question_id = q.id AND a.status IN ('Схвалена', 'Надіслана школяру'))
            FROM questions q
            ORDER BY q.id DESC
            LIMIT ? OFFSET ?
            """,
            (page_size, offset),
        ) as cursor:
            rows = await cursor.fetchall()

    if not rows:
        return "Запитань ще немає.", InlineKeyboardMarkup(inline_keyboard=[])

    lines = ["📊 Статуси запитань:\n"]
    for q_id, cat, status, ans_cnt in rows:
        lines.append(f"• №{q_id} ({cat}) — {status} [відповідей: {ans_cnt}/3]")

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"view_q_statuses_{page - 1}"))
    if offset + page_size < total:
        nav.append(InlineKeyboardButton(text="Далі ➡️", callback_data=f"view_q_statuses_{page + 1}"))
    kb = InlineKeyboardMarkup(inline_keyboard=[nav] if nav else [])
    return "\n".join(lines), kb


@router.message(F.text == "Статуси запитань", StateFilter("*"))
async def list_question_statuses(message: Message, state: FSMContext) -> None:
    await state.clear()
    role = await _is_mod_or_admin(message.from_user.id)
    if not role:
        await message.answer("Доступ заборонено.")
        return
    text, kb = await _build_statuses_view(0)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("view_q_statuses_"))
async def paginate_question_statuses(callback: CallbackQuery) -> None:
    role = await _is_mod_or_admin(callback.from_user.id)
    if not role:
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    page = int(callback.data.split("_")[3])
    text, kb = await _build_statuses_view(page)
    await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("mod_q_"))
async def moderate_question(callback: CallbackQuery, state: FSMContext) -> None:
    role = await _is_mod_or_admin(callback.from_user.id)
    if not role:
        await callback.answer("Доступ заборонено.", show_alert=True)
        return

    parts = callback.data.split("_")
    action = parts[2]
    q_id = int(parts[3])

    if action == "cl" and role != "moderator":
        await callback.answer("Уточнення запитує лише модератор.", show_alert=True)
        return

    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT schoolkid_id, category, text, status FROM questions WHERE id = ?", (q_id,)
        ) as cursor:
            q = await cursor.fetchone()

    if not q:
        await callback.answer("Запитання не знайдено.", show_alert=True)
        return

    schoolkid_id, category, text, current_status = q
    if current_status != "Очікує перевірки":
        await callback.answer(f"Це запитання вже оброблено (статус: {current_status}).", show_alert=True)
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        return

    if action == "app":
        now_iso = utc_now().isoformat()
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute(
                "UPDATE questions SET status = 'Схвалено', approved_at = ? WHERE id = ?",
                (now_iso, q_id),
            )
            await db.commit()

        await log_moderation_action(callback.from_user.id, "question", q_id, "approve")

        try:
            await callback.bot.send_message(
                schoolkid_id,
                "Дякуємо за запитання! Ми передали його студентам. "
                "Щойно відповіді будуть перевірені модератором, ти отримаєш їх у цьому боті.",
            )
        except Exception:
            pass

        await distribute_question_to_students(callback.bot, q_id, category, text, limit=3)

        async with aiosqlite.connect(DB_NAME) as db:
            async with db.execute("SELECT status FROM questions WHERE id = ?", (q_id,)) as c:
                row = await c.fetchone()
                new_status = row[0] if row else "Схвалено"

        await callback.message.edit_text(f"Готово ✅ Статус запитання №{q_id}: {new_status}.")

    elif action == "rej":
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute("UPDATE questions SET status = 'Відхилено' WHERE id = ?", (q_id,))
            await db.commit()

        await log_moderation_action(callback.from_user.id, "question", q_id, "reject")
        await callback.message.edit_text(f"Готово ✅ Статус запитання №{q_id}: Відхилено.")

        try:
            await callback.bot.send_message(
                schoolkid_id,
                f"На жаль, запитання №{q_id} не пройшло модерацію. "
                "Можливо, воно не відповідає правилам або його складно зрозуміти. "
                "Переглянь «Правила» і спробуй сформулювати ще раз.",
            )
        except Exception:
            pass

    elif action == "cl":
        await state.update_data(
            target_id=q_id,
            target_user_id=schoolkid_id,
            req_type="question",
            source_chat_id=callback.message.chat.id,
            source_msg_id=callback.message.message_id,
        )
        await state.set_state(ModState.waiting_for_mod_comment)
        await callback.message.answer(f"Введи коментар для уточнення запитання №{q_id}:")

    await callback.answer()


@router.callback_query(F.data.startswith("mod_ans_"))
async def moderate_answer(callback: CallbackQuery, state: FSMContext) -> None:
    role = await _is_mod_or_admin(callback.from_user.id)
    if not role:
        await callback.answer("Доступ заборонено.", show_alert=True)
        return

    parts = callback.data.split("_")
    action = parts[2]
    ans_id = int(parts[3])

    if action == "cl" and role != "moderator":
        await callback.answer("Уточнення запитує лише модератор.", show_alert=True)
        return

    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT question_id, student_id, text, status FROM answers WHERE id = ?", (ans_id,)
        ) as cursor:
            ans = await cursor.fetchone()

    if not ans:
        await callback.answer("Відповідь не знайдена.", show_alert=True)
        return

    q_id, student_id, ans_text, current_ans_status = ans
    if current_ans_status != "Очікує перевірки":
        await callback.answer(
            f"Ця відповідь уже оброблена (статус: {current_ans_status}).", show_alert=True
        )
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        return

    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT schoolkid_id, category, text, status, approved_at FROM questions WHERE id = ?",
            (q_id,),
        ) as cursor:
            q_data = await cursor.fetchone()
        async with db.execute(
            "SELECT student_name FROM users WHERE user_id = ?", (student_id,)
        ) as cursor:
            st_data = await cursor.fetchone()

    if not q_data:
        await callback.answer("Запитання не знайдено.", show_alert=True)
        return

    schoolkid_id, category, q_text, q_status, approved_at = q_data
    student_name = st_data[0] if st_data and st_data[0] else "Студент"

    if action == "app":
        if q_status not in OPEN_QUESTION_STATUSES:
            await callback.answer(
                f"Неможливо схвалити: запитання №{q_id} вже закрито ({q_status}).",
                show_alert=True,
            )
            return

        approved_count = await get_approved_answers_count(q_id)
        if approved_count >= 3:
            await callback.answer(
                f"На запитання №{q_id} вже надіслано 3 схвалені відповіді.",
                show_alert=True,
            )
            return

        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute("UPDATE answers SET status = 'Схвалена' WHERE id = ?", (ans_id,))
            await db.commit()

        await log_moderation_action(callback.from_user.id, "answer", ans_id, "approve")

        try:
            await callback.bot.send_message(
                student_id,
                f"Твою відповідь на запитання №{q_id} схвалено і передано школяру. Дякуємо за допомогу! 💙",
            )
        except Exception:
            pass

        delivered = False
        try:
            await callback.bot.send_message(
                schoolkid_id,
                f"📩 Відповідь на твоє запитання №{q_id}\n"
                f"Категорія: {category}\n"
                f"Твоє запитання: {q_text}\n"
                f"Відповідає {student_name}:\n"
                f"{ans_text}",
            )
            delivered = True
        except Exception:
            pass

        async with aiosqlite.connect(DB_NAME) as db:
            if delivered:
                await db.execute(
                    "UPDATE answers SET status = 'Надіслана школяру', sent_at = ? WHERE id = ?",
                    (utc_now().isoformat(), ans_id),
                )
            await db.execute(
                "UPDATE questions SET status = 'Отримано відповідь' WHERE id = ?",
                (q_id,),
            )
            await db.commit()

        await callback.message.edit_text(f"Готово ✅ Статус запитання №{q_id}: Отримано відповідь.")

    elif action == "rej":
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute("UPDATE answers SET status = 'Відхилена' WHERE id = ?", (ans_id,))
            await db.commit()

        await log_moderation_action(callback.from_user.id, "answer", ans_id, "reject")

        try:
            await callback.bot.send_message(
                student_id,
                f"На жаль, модератор не схвалив твою відповідь на запитання №{q_id}. "
                "Можливо, вона не відповідає правилам. Переглянь «Правила» — наступного разу все вийде.",
            )
        except Exception:
            pass

        # ФВ-4.4: якщо термін очікування вже сплив і не лишилось відповідей на модерації чи схвалених — закриваємо
        final_q_status = q_status
        if q_status in ("Схвалено", "Передано студентам", "Очікує відповіді") and approved_at:
            wait_days = await get_int_setting("wait_days", 5)
            try:
                approved_dt = datetime.fromisoformat(approved_at)
                if utc_now() - approved_dt >= timedelta(days=wait_days):
                    async with aiosqlite.connect(DB_NAME) as db:
                        async with db.execute(
                            """
                            SELECT COUNT(*) FROM answers
                            WHERE question_id = ? AND status IN ('Очікує перевірки', 'Потребує уточнення', 'Схвалена', 'Надіслана школяру')
                            """,
                            (q_id,),
                        ) as c:
                            remaining = (await c.fetchone())[0]
                        if remaining == 0:
                            await db.execute(
                                "UPDATE questions SET status = 'Завершено без відповіді' WHERE id = ?",
                                (q_id,),
                            )
                            await db.commit()
                            final_q_status = "Завершено без відповіді"
                            try:
                                await callback.bot.send_message(
                                    schoolkid_id,
                                    f"На жаль, за п’ять днів ніхто зі студентів не відповів на запитання №{q_id}. "
                                    "Очікування завершено. Ти можеш поставити нове запитання або переформулювати це.",
                                )
                            except Exception:
                                pass
            except ValueError:
                pass

        await callback.message.edit_text(
            f"Готово ✅ Відповідь відхилено. Статус запитання №{q_id}: {final_q_status}."
        )

    elif action == "cl":
        await state.update_data(
            target_id=ans_id,
            target_q_id=q_id,
            target_user_id=student_id,
            req_type="answer",
            source_chat_id=callback.message.chat.id,
            source_msg_id=callback.message.message_id,
        )
        await state.set_state(ModState.waiting_for_mod_comment)
        await callback.message.answer(f"Введи коментар для уточнення відповіді на запитання №{q_id}:")

    await callback.answer()


@router.message(ModState.waiting_for_mod_comment)
async def process_mod_comment(message: Message, state: FSMContext) -> None:
    role = await get_effective_role(message.from_user.id)
    if role != "moderator":
        await state.clear()
        return

    if not message.text or not message.text.strip():
        await message.answer("Введи коментар текстом.")
        return

    comment = message.text.strip()
    data = await state.get_data()
    target_user_id = data.get("target_user_id")
    target_id = data.get("target_id")
    req_type = data.get("req_type")

    if req_type == "question":
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute(
                "UPDATE questions SET status = 'Потребує уточнення', moderator_comment = ? WHERE id = ?",
                (comment, target_id),
            )
            await db.commit()

        await log_moderation_action(message.from_user.id, "question", target_id, "clarify", comment)

        # Встановлюємо FSM-стан школяра + резервна кнопка
        user_state = FSMContext(
            storage=state.storage,
            key=StorageKey(bot_id=message.bot.id, chat_id=target_user_id, user_id=target_user_id),
        )
        await user_state.set_state(SchoolkidState.waiting_for_clarification)
        await user_state.update_data(clarify_q_id=target_id)

        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=f"✏️ Виправити запитання №{target_id}", callback_data=f"clarify_q_{target_id}")]
            ]
        )
        try:
            await message.bot.send_message(
                target_user_id,
                f"Модератор просить уточнити твоє запитання №{target_id}. "
                f"Надішли виправлений текст — він знову пройде перевірку.\n"
                f"Коментар модератора: {comment}",
                reply_markup=kb,
            )
        except Exception:
            pass

        result_text = f"Готово ✅ Статус запитання №{target_id}: Потребує уточнення."

    else:
        q_id = data.get("target_q_id")
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute(
                "UPDATE answers SET status = 'Потребує уточнення', moderator_comment = ? WHERE id = ?",
                (comment, target_id),
            )
            await db.commit()

        await log_moderation_action(message.from_user.id, "answer", target_id, "clarify", comment)

        user_state = FSMContext(
            storage=state.storage,
            key=StorageKey(bot_id=message.bot.id, chat_id=target_user_id, user_id=target_user_id),
        )
        await user_state.set_state(StudentState.waiting_for_clarification)
        await user_state.update_data(clarify_ans_id=target_id)

        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=f"✏️ Виправити відповідь", callback_data=f"clarify_ans_{target_id}")]
            ]
        )
        try:
            await message.bot.send_message(
                target_user_id,
                f"Модератор просить уточнити твою відповідь на запитання №{q_id}. "
                f"Надішли виправлений текст — він знову пройде перевірку.\n"
                f"Коментар модератора: {comment}",
                reply_markup=kb,
            )
        except Exception:
            pass

        result_text = f"Готово ✅ Відповідь на запитання №{q_id} повернуто на уточнення."

    source_chat_id = data.get("source_chat_id")
    source_msg_id = data.get("source_msg_id")
    if source_chat_id and source_msg_id:
        try:
            await message.bot.edit_message_text(
                result_text, chat_id=source_chat_id, message_id=source_msg_id
            )
        except Exception:
            pass

    await state.clear()
    await message.answer(result_text)


@router.callback_query(F.data.startswith("mod_rep_"))
async def moderator_report_start(callback: CallbackQuery, state: FSMContext) -> None:
    role = await get_effective_role(callback.from_user.id)
    if role != "moderator":
        await callback.answer("Повідомляти про порушення може лише модератор.", show_alert=True)
        return

    parts = callback.data.split("_")
    target_kind = "question" if parts[2] == "q" else "answer"
    target_id = int(parts[3])

    await state.update_data(rep_type=target_kind, rep_target_id=target_id)
    await state.set_state(ModState.waiting_for_violation_reason)
    await callback.message.answer(
        f"Опиши порушення для {'запитання' if target_kind == 'question' else 'відповіді'} №{target_id}:"
    )
    await callback.answer()


@router.message(ModState.waiting_for_violation_reason)
async def moderator_report_submit(message: Message, state: FSMContext) -> None:
    role = await get_effective_role(message.from_user.id)
    if role != "moderator":
        await state.clear()
        return

    if not message.text or not message.text.strip():
        await message.answer("Введи опис порушення текстом.")
        return

    reason = message.text.strip()
    data = await state.get_data()
    rep_type = data.get("rep_type")
    target_id = data.get("rep_target_id")

    offender_id = None
    content_preview = ""
    async with aiosqlite.connect(DB_NAME) as db:
        if rep_type == "question":
            async with db.execute(
                "SELECT schoolkid_id, text FROM questions WHERE id = ?", (target_id,)
            ) as c:
                row = await c.fetchone()
                if row:
                    offender_id, content_preview = row[0], row[1]
        else:
            async with db.execute(
                "SELECT student_id, text FROM answers WHERE id = ?", (target_id,)
            ) as c:
                row = await c.fetchone()
                if row:
                    offender_id, content_preview = row[0], row[1]

    report_id = await create_violation_report(
        message.from_user.id, rep_type, target_id, offender_id, reason
    )
    await log_moderation_action(
        message.from_user.id, rep_type, target_id, "report_violation", reason
    )
    await state.clear()

    admin_msg = (
        f"⚠️ Повідомлення про порушення №{report_id}\n"
        f"Модератор: {message.from_user.id}\n"
        f"Об’єкт: {rep_type} №{target_id}\n"
        f"Автор (user_id): {offender_id}\n"
        f"Причина: {reason}\n\n"
        f"Текст:\n{content_preview[:400]}"
    )
    kb = None
    if offender_id:
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="👤 Профіль порушника", callback_data=f"adm_user_{offender_id}")]
            ]
        )

    for admin_id in ADMIN_IDS:
        try:
            await message.bot.send_message(admin_id, admin_msg, reply_markup=kb)
        except Exception:
            pass

    await message.answer("Повідомлення про порушення надіслано адміністратору ✅")
