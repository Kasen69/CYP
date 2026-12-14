from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from app.config import OPEN_QUESTION_STATUSES
from app.database import (
    create_answer,
    get_answer,
    get_approved_answers_count,
    get_categories,
    get_effective_role,
    get_question,
    get_student_active_answer_status,
    get_user,
    skip_question_for_student,
    update_answer_text_for_resubmit,
    update_student_categories,
    update_student_profile,
)
from app.keyboards.inline import get_categories_with_done_keyboard
from app.keyboards.reply import get_student_keyboard
from app.services.workflow import notify_moderators_answer
from app.texts import NON_TEXT_ERROR

router = Router()


class StudentState(StatesGroup):
    waiting_for_name = State()
    waiting_for_categories = State()
    waiting_for_answer = State()
    waiting_for_clarification = State()


def _extract_non_empty_text(message: Message) -> tuple[str | None, str | None]:
    if not message.text or not message.text.strip():
        return None, NON_TEXT_ERROR
    return message.text.strip(), None


async def _can_student_answer(q_id: int, student_id: int) -> str | None:
    question = await get_question(q_id)
    if not question or question["status"] not in OPEN_QUESTION_STATUSES:
        return "Це запитання вже закрито і більше не приймає відповідей."

    if await get_approved_answers_count(q_id) >= 3:
        return "На це запитання вже отримано максимальну кількість відповідей (3)."

    existing_status = await get_student_active_answer_status(q_id, student_id)
    if existing_status:
        if existing_status in ("Очікує перевірки", "Потребує уточнення"):
            return "Твоя попередня відповідь на це запитання ще на розгляді."
        return "Ти вже надіслав відповідь на це запитання."
    return None


@router.message(F.text == "Мої категорії", StateFilter("*"))
async def student_my_categories(message: Message, state: FSMContext) -> None:
    await state.clear()
    if await get_effective_role(message.from_user.id) != "student":
        await message.answer("Змінювати категорії можуть лише студенти.")
        return

    user = await get_user(message.from_user.id)
    categories = await get_categories()
    raw_cats = user.get("categories") if user else ""
    current_cats = [c.strip() for c in (raw_cats or "").split(",") if c.strip() in categories]

    await state.update_data(selected_cats=current_cats, is_onboarding=False)
    await state.set_state(StudentState.waiting_for_categories)

    cats_display = ", ".join(current_cats) if current_cats else "не обрано"
    await message.answer(
        f"Твої категорії: {cats_display}\n"
        "Хочеш змінити? Познач потрібні та натисни «Готово».",
        reply_markup=get_categories_with_done_keyboard(categories, current_cats),
    )


@router.callback_query(F.data.startswith("st_cat_"), StudentState.waiting_for_categories)
async def student_toggle_category(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    selected: list[str] = list(data.get("selected_cats", []))
    categories = await get_categories()
    suffix = callback.data.split("_", 2)[2]

    if suffix == "done":
        if not selected:
            await callback.answer(
                "Обери хоча б одну категорію, щоб отримувати запитання.",
                show_alert=True,
            )
            return

        user_id = callback.from_user.id
        cats_display = ", ".join(selected)
        if data.get("is_onboarding", False):
            name = data.get("name", "Студент")
            await update_student_profile(user_id, name, selected)
            await state.clear()
            try:
                await callback.message.edit_reply_markup(reply_markup=None)
            except Exception:
                pass
            await callback.message.answer(
                f"Профіль налаштовано ✅\n"
                f"Ім’я: {name}\n"
                f"Категорії: {cats_display}\n"
                "Коли з’явиться запитання з твоєї категорії, бот надішле його тобі.",
                reply_markup=get_student_keyboard(),
            )
        else:
            await update_student_categories(user_id, selected)
            await state.clear()
            await callback.message.edit_text(
                f"Категорії оновлено ✅\nТвої категорії: {cats_display}"
            )
        await callback.answer()
        return

    try:
        idx = int(suffix)
    except ValueError:
        await callback.answer("Некоректна категорія.", show_alert=True)
        return

    if idx < 0 or idx >= len(categories):
        await callback.answer("Категорію не знайдено.", show_alert=True)
        return

    cat = categories[idx]
    if cat in selected:
        selected.remove(cat)
    else:
        selected.append(cat)

    await state.update_data(selected_cats=selected)
    await callback.message.edit_reply_markup(
        reply_markup=get_categories_with_done_keyboard(categories, selected)
    )
    await callback.answer()


@router.callback_query(F.data.startswith("answer_q_"))
async def student_answer_question(callback: CallbackQuery, state: FSMContext) -> None:
    user_id = callback.from_user.id
    if await get_effective_role(user_id) != "student":
        await callback.answer("Відповідати на запитання можуть лише студенти.", show_alert=True)
        return

    try:
        q_id = int(callback.data.split("_")[2])
    except (ValueError, IndexError):
        await callback.answer("Некоректний запит.", show_alert=True)
        return

    err = await _can_student_answer(q_id, user_id)
    if err:
        await callback.answer(err, show_alert=True)
        return

    await state.update_data(answering_q_id=q_id)
    await state.set_state(StudentState.waiting_for_answer)
    await callback.message.answer(
        "Напиши відповідь одним повідомленням.\n"
        "• тільки текст.\n"
        "Відповідай чесно і зі свого досвіду 🙂"
    )
    await callback.answer()


@router.callback_query(F.data.startswith("skip_q_"))
async def student_skip_question(callback: CallbackQuery) -> None:
    user_id = callback.from_user.id
    if await get_effective_role(user_id) != "student":
        await callback.answer("Ця дія недоступна.", show_alert=True)
        return

    try:
        q_id = int(callback.data.split("_")[2])
    except (ValueError, IndexError):
        await callback.answer("Некоректний запит.", show_alert=True)
        return

    await skip_question_for_student(q_id, user_id)
    await callback.message.edit_text(
        f"Гаразд, запитання №{q_id} пропущено. Інші студенти зможуть на нього відповісти."
    )
    await callback.answer()


@router.callback_query(F.data.startswith("clarify_ans_"))
async def student_start_clarification(callback: CallbackQuery, state: FSMContext) -> None:
    user_id = callback.from_user.id
    if await get_effective_role(user_id) != "student":
        await callback.answer("Ця дія недоступна.", show_alert=True)
        return

    try:
        ans_id = int(callback.data.split("_")[2])
    except (ValueError, IndexError):
        await callback.answer("Некоректний запит.", show_alert=True)
        return

    ans = await get_answer(ans_id)
    if not ans or ans["student_id"] != user_id or ans["status"] != "Потребує уточнення":
        await callback.answer("Ця відповідь уже не потребує уточнення.", show_alert=True)
        return

    await state.update_data(clarify_ans_id=ans_id)
    await state.set_state(StudentState.waiting_for_clarification)
    await callback.message.answer(
        f"Надішли виправлений текст відповіді на запитання №{ans['question_id']} одним повідомленням."
    )
    await callback.answer()


@router.message(StudentState.waiting_for_name)
async def student_save_name(message: Message, state: FSMContext) -> None:
    name, error = _extract_non_empty_text(message)
    if error:
        await message.answer(error)
        return

    if len(name) > 100:
        await message.answer("Вкажи ім’я текстом (до 100 символів).")
        return

    categories = await get_categories()
    await state.update_data(name=name, selected_cats=[], is_onboarding=True)
    await state.set_state(StudentState.waiting_for_categories)
    await message.answer(
        f"Приємно познайомитися, {name}!\n"
        "Обери категорії, в яких готовий відповідати на запитання. Можна обрати кілька. Коли закінчиш — натисни «Готово».\n"
        "⚠️ «Гуртожиток» обирай лише тоді, якщо сам жив або живеш у гуртожитку.",
        reply_markup=get_categories_with_done_keyboard(categories, []),
    )


@router.message(StudentState.waiting_for_answer)
async def student_receive_answer(message: Message, state: FSMContext) -> None:
    user_id = message.from_user.id
    if await get_effective_role(user_id) != "student":
        await state.clear()
        await message.answer("Відповідати на запитання можуть лише студенти.")
        return

    text, error = _extract_non_empty_text(message)
    if error:
        await message.answer(error)
        return

    q_id = (await state.get_data()).get("answering_q_id")
    if not q_id:
        await state.clear()
        return

    err = await _can_student_answer(q_id, user_id)
    if err:
        await state.clear()
        await message.answer(err)
        return

    ans_id = await create_answer(q_id, user_id, text)
    question = await get_question(q_id)
    user = await get_user(user_id)
    await state.clear()

    await message.answer(
        f"Дякуємо! Відповідь на запитання №{q_id} надіслано модератору. Після перевірки її отримає школяр.",
        reply_markup=get_student_keyboard(),
    )
    cat = question["category"] if question else "Інше"
    q_text = question["text"] if question else ""
    st_name = (user.get("student_name") if user else None) or "Студент"
    await notify_moderators_answer(message.bot, ans_id, q_id, cat, q_text, st_name, text)


@router.message(StudentState.waiting_for_clarification)
async def student_receive_clarification(message: Message, state: FSMContext) -> None:
    user_id = message.from_user.id
    if await get_effective_role(user_id) != "student":
        await state.clear()
        return

    text, error = _extract_non_empty_text(message)
    if error:
        await message.answer(error)
        return

    ans_id = (await state.get_data()).get("clarify_ans_id")
    if not ans_id:
        await state.clear()
        return

    res = await update_answer_text_for_resubmit(ans_id, user_id, text)
    if not res:
        await state.clear()
        await message.answer("Ця відповідь уже не очікує уточнення.")
        return

    q_id = res["question_id"]
    if res["closed"] or await get_approved_answers_count(q_id) >= 3:
        await state.clear()
        await message.answer("На жаль, це запитання вже закрито.")
        return

    user = await get_user(user_id)
    await state.clear()
    await message.answer(
        f"Дякуємо! Відповідь на запитання №{q_id} надіслано модератору. Після перевірки її отримає школяр.",
        reply_markup=get_student_keyboard(),
    )
    st_name = (user.get("student_name") if user else None) or "Студент"
    await notify_moderators_answer(
        message.bot, ans_id, q_id, res["category"], res["q_text"], st_name, text
    )
