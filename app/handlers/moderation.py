from __future__ import annotations

from datetime import datetime, timedelta

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.base import StorageKey
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app import config
from app.config import OPEN_QUESTION_STATUSES
from app.database import (
    approve_answer,
    approve_question,
    close_question_no_answer_if_idle,
    create_violation_report,
    get_answer,
    get_approved_answers_count,
    get_effective_role,
    get_int_setting,
    get_question,
    get_user,
    list_pending_answers,
    list_pending_questions,
    list_question_statuses,
    log_moderation_action,
    mark_answer_sent,
    reject_answer,
    reject_question,
    set_answer_clarification,
    set_question_clarification,
    utc_now,
)
from app.handlers.schoolkid import SchoolkidState
from app.handlers.student import StudentState
from app.keyboards.inline import get_mod_answer_keyboard, get_mod_question_keyboard
from app.services.workflow import distribute_question_to_students

router = Router()


class ModState(StatesGroup):
    waiting_for_mod_comment = State()
    waiting_for_violation_reason = State()


async def _is_mod_or_admin(user_id: int) -> str | None:
    role = await get_effective_role(user_id)
    return role if role in ("moderator", "admin") else None


@router.message(F.text == "Запитання на перевірку", StateFilter("*"))
async def list_pending_questions_handler(message: Message, state: FSMContext) -> None:
    await state.clear()
    role = await _is_mod_or_admin(message.from_user.id)
    if not role:
        await message.answer("Доступ заборонено.")
        return

    rows = await list_pending_questions(limit=10)
    include_extra = role == "moderator"
    statuses_kb = (
        InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="📊 Статуси запитань", callback_data="view_q_statuses_0")]
            ]
        )
        if role == "admin"
        else None
    )

    if not rows:
        await message.answer("Немає запитань, що очікують перевірки ✅", reply_markup=statuses_kb)
        return

    for q in rows:
        await message.answer(
            f"🔎 Запитання на перевірку №{q['id']}\nКатегорія: {q['category']}\n\n{q['text']}",
            reply_markup=get_mod_question_keyboard(
                q["id"], include_clarify=include_extra, include_report=include_extra
            ),
        )

    if statuses_kb:
        await message.answer("Перегляд статусів запитань:", reply_markup=statuses_kb)


@router.message(F.text == "Відповіді на перевірку", StateFilter("*"))
async def list_pending_answers_handler(message: Message, state: FSMContext) -> None:
    await state.clear()
    role = await _is_mod_or_admin(message.from_user.id)
    if not role:
        await message.answer("Доступ заборонено.")
        return

    rows = await list_pending_answers(limit=10)
    if not rows:
        await message.answer("Немає відповідей, що очікують перевірки ✅")
        return

    include_extra = role == "moderator"
    for item in rows:
        await message.answer(
            f"🔎 Відповідь на перевірку\n"
            f"Запитання №{item['question_id']} · {item['category']}\n"
            f"{item['q_text']}\n\n"
            f"Відповідь від {item['student_name']}:\n"
            f"{item['ans_text']}",
            reply_markup=get_mod_answer_keyboard(
                item["id"], include_clarify=include_extra, include_report=include_extra
            ),
        )


async def _build_statuses_view(page: int = 0) -> tuple[str, InlineKeyboardMarkup]:
    page_size = 10
    offset = page * page_size
    rows, total = await list_question_statuses(limit=page_size, offset=offset)

    if not rows:
        return "Запитань ще немає.", InlineKeyboardMarkup(inline_keyboard=[])

    lines = ["📊 Статуси запитань:\n"]
    for row in rows:
        lines.append(
            f"• №{row['id']} ({row['category']}) — {row['status']} [відповідей: {row['answer_count']}/3]"
        )

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"view_q_statuses_{page - 1}"))
    if offset + page_size < total:
        nav.append(InlineKeyboardButton(text="Далі ➡️", callback_data=f"view_q_statuses_{page + 1}"))
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=[nav] if nav else [])


@router.message(F.text == "Статуси запитань", StateFilter("*"))
async def list_question_statuses_handler(message: Message, state: FSMContext) -> None:
    await state.clear()
    if not await _is_mod_or_admin(message.from_user.id):
        await message.answer("Доступ заборонено.")
        return
    text, kb = await _build_statuses_view(0)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("view_q_statuses_"))
async def paginate_question_statuses(callback: CallbackQuery) -> None:
    if not await _is_mod_or_admin(callback.from_user.id):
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
    action, q_id = parts[2], int(parts[3])

    if action == "cl" and role != "moderator":
        await callback.answer("Уточнення запитує лише модератор.", show_alert=True)
        return

    question = await get_question(q_id)
    if not question:
        await callback.answer("Запитання не знайдено.", show_alert=True)
        return

    if question["status"] != "Очікує перевірки":
        await callback.answer(
            f"Це запитання вже оброблено (статус: {question['status']}).", show_alert=True
        )
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        return

    schoolkid_id = question["schoolkid_id"]
    if action == "app":
        await approve_question(q_id)
        await log_moderation_action(callback.from_user.id, "question", q_id, "approve")
        try:
            await callback.bot.send_message(
                schoolkid_id,
                "Дякуємо за запитання! Ми передали його студентам. "
                "Щойно відповіді будуть перевірені модератором, ти отримаєш їх у цьому боті.",
            )
        except Exception:
            pass

        await distribute_question_to_students(
            callback.bot, q_id, question["category"], question["text"], limit=3
        )
        refreshed = await get_question(q_id)
        new_status = refreshed["status"] if refreshed else "Схвалено"
        await callback.message.edit_text(f"Готово ✅ Статус запитання №{q_id}: {new_status}.")

    elif action == "rej":
        await reject_question(q_id)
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
    action, ans_id = parts[2], int(parts[3])

    if action == "cl" and role != "moderator":
        await callback.answer("Уточнення запитує лише модератор.", show_alert=True)
        return

    ans = await get_answer(ans_id)
    if not ans:
        await callback.answer("Відповідь не знайдена.", show_alert=True)
        return

    if ans["status"] != "Очікує перевірки":
        await callback.answer(
            f"Ця відповідь уже оброблена (статус: {ans['status']}).", show_alert=True
        )
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        return

    q_id = ans["question_id"]
    student_id = ans["student_id"]
    question = await get_question(q_id)
    if not question:
        await callback.answer("Запитання не знайдено.", show_alert=True)
        return

    student_user = await get_user(student_id)
    student_name = (student_user.get("student_name") if student_user else None) or "Студент"
    schoolkid_id = question["schoolkid_id"]

    if action == "app":
        if question["status"] not in OPEN_QUESTION_STATUSES:
            await callback.answer(
                f"Неможливо схвалити: запитання №{q_id} вже закрито ({question['status']}).",
                show_alert=True,
            )
            return
        if await get_approved_answers_count(q_id) >= 3:
            await callback.answer(
                f"На запитання №{q_id} вже надіслано 3 схвалені відповіді.", show_alert=True
            )
            return

        await approve_answer(ans_id)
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
                f"Категорія: {question['category']}\n"
                f"Твоє запитання: {question['text']}\n"
                f"Відповідає {student_name}:\n"
                f"{ans['text']}",
            )
            delivered = True
        except Exception:
            pass

        await mark_answer_sent(ans_id, q_id, delivered)
        await callback.message.edit_text(f"Готово ✅ Статус запитання №{q_id}: Отримано відповідь.")

    elif action == "rej":
        await reject_answer(ans_id)
        await log_moderation_action(callback.from_user.id, "answer", ans_id, "reject")
        try:
            await callback.bot.send_message(
                student_id,
                f"На жаль, модератор не схвалив твою відповідь на запитання №{q_id}. "
                "Можливо, вона не відповідає правилам. Переглянь «Правила» — наступного разу все вийде.",
            )
        except Exception:
            pass

        final_q_status = question["status"]
        approved_at = question.get("approved_at")
        if final_q_status in ("Схвалено", "Передано студентам", "Очікує відповіді") and approved_at:
            wait_days = await get_int_setting("wait_days", 5)
            try:
                if utc_now() - datetime.fromisoformat(approved_at) >= timedelta(days=wait_days):
                    if await close_question_no_answer_if_idle(q_id):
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
    if await get_effective_role(message.from_user.id) != "moderator":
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

    user_state = FSMContext(
        storage=state.storage,
        key=StorageKey(bot_id=message.bot.id, chat_id=target_user_id, user_id=target_user_id),
    )

    if req_type == "question":
        await set_question_clarification(target_id, comment)
        await log_moderation_action(message.from_user.id, "question", target_id, "clarify", comment)
        await user_state.set_state(SchoolkidState.waiting_for_clarification)
        await user_state.update_data(clarify_q_id=target_id)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=f"✏️ Виправити запитання №{target_id}",
                        callback_data=f"clarify_q_{target_id}",
                    )
                ]
            ]
        )
        prompt = (
            f"Модератор просить уточнити твоє запитання №{target_id}. "
            f"Надішли виправлений текст — він знову пройде перевірку.\n"
            f"Коментар модератора: {comment}"
        )
        result_text = f"Готово ✅ Статус запитання №{target_id}: Потребує уточнення."
    else:
        q_id = data.get("target_q_id")
        await set_answer_clarification(target_id, comment)
        await log_moderation_action(message.from_user.id, "answer", target_id, "clarify", comment)
        await user_state.set_state(StudentState.waiting_for_clarification)
        await user_state.update_data(clarify_ans_id=target_id)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="✏️ Виправити відповідь",
                        callback_data=f"clarify_ans_{target_id}",
                    )
                ]
            ]
        )
        prompt = (
            f"Модератор просить уточнити твою відповідь на запитання №{q_id}. "
            f"Надішли виправлений текст — він знову пройде перевірку.\n"
            f"Коментар модератора: {comment}"
        )
        result_text = f"Готово ✅ Відповідь на запитання №{q_id} повернуто на уточнення."

    try:
        await message.bot.send_message(target_user_id, prompt, reply_markup=kb)
    except Exception:
        pass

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
    if await get_effective_role(callback.from_user.id) != "moderator":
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
    if await get_effective_role(message.from_user.id) != "moderator":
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
    if rep_type == "question":
        q = await get_question(target_id)
        if q:
            offender_id, content_preview = q["schoolkid_id"], q["text"]
    else:
        ans = await get_answer(target_id)
        if ans:
            offender_id, content_preview = ans["student_id"], ans["text"]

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
    kb = (
        InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="👤 Профіль порушника", callback_data=f"adm_user_{offender_id}")]
            ]
        )
        if offender_id
        else None
    )
    for admin_id in config.ADMIN_IDS:
        try:
            await message.bot.send_message(admin_id, admin_msg, reply_markup=kb)
        except Exception:
            pass

    await message.answer("Повідомлення про порушення надіслано адміністратору ✅")
