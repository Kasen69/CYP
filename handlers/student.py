from datetime import datetime
import aiosqlite
from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from config import DB_NAME
from database import (
    get_categories,
    get_effective_role,
    get_user,
    update_student_categories,
    update_student_profile,
    utc_now,
)
from keyboards.inline import get_categories_with_done_keyboard
from keyboards.reply import get_student_keyboard
from services.workflow import get_approved_answers_count, notify_moderators_answer

router = Router()

OPEN_QUESTION_STATUSES = (
    "Схвалено",
    "Передано студентам",
    "Очікує відповіді",
    "Отримано відповідь",
)


class StudentState(StatesGroup):
    waiting_for_name = State()
    waiting_for_categories = State()
    waiting_for_answer = State()
    waiting_for_clarification = State()


@router.message(StudentState.waiting_for_name)
async def student_save_name(message: Message, state: FSMContext) -> None:
    if not message.text:
        await message.answer("Бот приймає лише текстові повідомлення. Напиши, будь ласка, текстом.")
        return

    name = message.text.strip()
    if not name or len(name) > 100:
        await message.answer("Вкажи ім’я текстом (від 1 до 100 символів).")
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


@router.message(F.text == "Мої категорії", StateFilter("*"))
async def student_my_categories(message: Message, state: FSMContext) -> None:
    role = await get_effective_role(message.from_user.id)
    if role != "student":
        await message.answer("Змінювати категорії можуть лише студенти.")
        return

    user = await get_user(message.from_user.id)
    categories = await get_categories()
    raw_cats = user.get("categories") if user else ""
    current_cats = [c.strip() for c in (raw_cats or "").split(",") if c.strip() in categories]

    await state.clear()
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
        is_onboarding = data.get("is_onboarding", False)

        if is_onboarding:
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


async def _can_student_answer(q_id: int, student_id: int) -> str | None:
    """Return error reason if student cannot submit a new answer for q_id, else None."""
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT status FROM questions WHERE id = ?", (q_id,)) as cursor:
            q_row = await cursor.fetchone()
        if not q_row or q_row[0] not in OPEN_QUESTION_STATUSES:
            return "Це запитання вже закрито і більше не приймає відповідей."

        approved_count = await get_approved_answers_count(q_id)
        if approved_count >= 3:
            return "На це запитання вже отримано максимальну кількість відповідей (3)."

        async with db.execute(
            """
            SELECT status FROM answers
            WHERE question_id = ? AND student_id = ? AND status != 'Відхилена'
            LIMIT 1
            """,
            (q_id, student_id),
        ) as cursor:
            existing = await cursor.fetchone()
        if existing:
            if existing[0] in ("Очікує перевірки", "Потребує уточнення"):
                return "Твоя попередня відповідь на це запитання ще на розгляді."
            return "Ти вже надіслав відповідь на це запитання."
    return None


@router.callback_query(F.data.startswith("answer_q_"))
async def student_answer_question(callback: CallbackQuery, state: FSMContext) -> None:
    user_id = callback.from_user.id
    role = await get_effective_role(user_id)
    if role != "student":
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
        "• тільки текст;\n"
        "• від 20 до 3000 символів.\n"
        "Відповідай чесно і зі свого досвіду 🙂"
    )
    await callback.answer()


@router.callback_query(F.data.startswith("skip_q_"))
async def student_skip_question(callback: CallbackQuery) -> None:
    user_id = callback.from_user.id
    role = await get_effective_role(user_id)
    if role != "student":
        await callback.answer("Ця дія недоступна.", show_alert=True)
        return

    try:
        q_id = int(callback.data.split("_")[2])
    except (ValueError, IndexError):
        await callback.answer("Некоректний запит.", show_alert=True)
        return

    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            """
            INSERT INTO question_assignments (question_id, student_id, status)
            VALUES (?, ?, 'skipped')
            ON CONFLICT(question_id, student_id) DO UPDATE SET status = 'skipped'
            """,
            (q_id, user_id),
        )
        await db.execute(
            """
            UPDATE questions SET status = 'Очікує відповіді'
            WHERE id = ? AND status = 'Передано студентам'
            """,
            (q_id,),
        )
        await db.commit()

    await callback.message.edit_text(
        f"Гаразд, запитання №{q_id} пропущено. Інші студенти зможуть на нього відповісти."
    )
    await callback.answer()


@router.callback_query(F.data.startswith("clarify_ans_"))
async def student_start_clarification(callback: CallbackQuery, state: FSMContext) -> None:
    user_id = callback.from_user.id
    role = await get_effective_role(user_id)
    if role != "student":
        await callback.answer("Ця дія недоступна.", show_alert=True)
        return

    try:
        ans_id = int(callback.data.split("_")[2])
    except (ValueError, IndexError):
        await callback.answer("Некоректний запит.", show_alert=True)
        return

    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT question_id, student_id, status FROM answers WHERE id = ?", (ans_id,)
        ) as cursor:
            row = await cursor.fetchone()

    if not row or row[1] != user_id or row[2] != "Потребує уточнення":
        await callback.answer("Ця відповідь уже не потребує уточнення.", show_alert=True)
        return

    await state.update_data(clarify_ans_id=ans_id)
    await state.set_state(StudentState.waiting_for_clarification)
    await callback.message.answer(
        f"Надішли виправлений текст відповіді на запитання №{row[0]} одним повідомленням (від 20 до 3000 символів)."
    )
    await callback.answer()


def _validate_answer_text(message: Message) -> tuple[str | None, str | None]:
    if not message.text:
        return None, "Бот приймає лише текстові повідомлення. Напиши, будь ласка, текстом."
    text = message.text.strip()
    if len(text) < 20 or len(text) > 3000:
        return (
            None,
            f"Відповідь має бути від 20 до 3000 символів. Зараз у ній {len(text)}. Спробуй ще раз.",
        )
    return text, None


@router.message(StudentState.waiting_for_answer)
async def student_receive_answer(message: Message, state: FSMContext) -> None:
    user_id = message.from_user.id
    role = await get_effective_role(user_id)
    if role != "student":
        await state.clear()
        await message.answer("Відповідати на запитання можуть лише студенти.")
        return

    text, error = _validate_answer_text(message)
    if error:
        await message.answer(error)
        return

    data = await state.get_data()
    q_id = data.get("answering_q_id")
    if not q_id:
        await state.clear()
        return

    err = await _can_student_answer(q_id, user_id)
    if err:
        await state.clear()
        await message.answer(err)
        return

    now = utc_now().isoformat()
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "INSERT INTO answers (question_id, student_id, text, status, created_at) "
            "VALUES (?, ?, ?, 'Очікує перевірки', ?)",
            (q_id, user_id, text, now),
        ) as cursor:
            ans_id = cursor.lastrowid
        await db.execute(
            """
            INSERT INTO question_assignments (question_id, student_id, status)
            VALUES (?, ?, 'answered')
            ON CONFLICT(question_id, student_id) DO UPDATE SET status = 'answered'
            """,
            (q_id, user_id),
        )
        async with db.execute(
            "SELECT category, text FROM questions WHERE id = ?", (q_id,)
        ) as cursor:
            q_data = await cursor.fetchone()
        async with db.execute(
            "SELECT student_name FROM users WHERE user_id = ?", (user_id,)
        ) as cursor:
            st_data = await cursor.fetchone()
        await db.commit()

    await state.clear()
    await message.answer(
        f"Дякуємо! Відповідь на запитання №{q_id} надіслано модератору. Після перевірки її отримає школяр.",
        reply_markup=get_student_keyboard(),
    )

    cat, q_text = q_data if q_data else ("Інше", "")
    st_name = st_data[0] if st_data and st_data[0] else "Студент"
    await notify_moderators_answer(message.bot, ans_id, q_id, cat, q_text, st_name, text)


@router.message(StudentState.waiting_for_clarification)
async def student_receive_clarification(message: Message, state: FSMContext) -> None:
    user_id = message.from_user.id
    role = await get_effective_role(user_id)
    if role != "student":
        await state.clear()
        return

    text, error = _validate_answer_text(message)
    if error:
        await message.answer(error)
        return

    data = await state.get_data()
    ans_id = data.get("clarify_ans_id")

    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT question_id, status FROM answers WHERE id = ? AND student_id = ?",
            (ans_id, user_id),
        ) as cursor:
            row = await cursor.fetchone()

        if not row or row[1] != "Потребує уточнення":
            await state.clear()
            await message.answer("Ця відповідь уже не очікує уточнення.")
            return

        q_id = row[0]
        async with db.execute(
            "SELECT category, text, status FROM questions WHERE id = ?", (q_id,)
        ) as cursor:
            q_data = await cursor.fetchone()
        if not q_data or q_data[2] not in OPEN_QUESTION_STATUSES or await get_approved_answers_count(q_id) >= 3:
            await state.clear()
            await message.answer("На жаль, це запитання вже закрито.")
            return

        await db.execute(
            "UPDATE answers SET text = ?, status = 'Очікує перевірки', moderator_comment = NULL WHERE id = ?",
            (text, ans_id),
        )
        async with db.execute(
            "SELECT student_name FROM users WHERE user_id = ?", (user_id,)
        ) as cursor:
            st_data = await cursor.fetchone()
        await db.commit()

    await state.clear()
    await message.answer(
        f"Дякуємо! Відповідь на запитання №{q_id} надіслано модератору. Після перевірки її отримає школяр.",
        reply_markup=get_student_keyboard(),
    )
    cat, q_text, _ = q_data
    st_name = st_data[0] if st_data and st_data[0] else "Студент"
    await notify_moderators_answer(message.bot, ans_id, q_id, cat, q_text, st_name, text)
