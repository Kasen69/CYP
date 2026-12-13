import aiosqlite
from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from config import DB_NAME
from database import get_categories, get_effective_role, update_user_nickname, utc_now
from keyboards.inline import get_categories_keyboard
from keyboards.reply import get_schoolkid_keyboard
from services.workflow import notify_moderators_question

router = Router()


class SchoolkidState(StatesGroup):
    waiting_for_nickname = State()
    waiting_for_question = State()
    waiting_for_clarification = State()


@router.message(F.text == "Поставити питання", StateFilter("*"))
async def schoolkid_ask_menu(message: Message, state: FSMContext) -> None:
    role = await get_effective_role(message.from_user.id)
    if role != "schoolkid":
        await message.answer("Ставити запитання можуть лише школярі.")
        return

    await state.clear()
    categories = await get_categories()
    await message.answer(
        "Обери категорію, до якої належить твоє запитання:",
        reply_markup=get_categories_keyboard(categories),
    )


@router.callback_query(F.data.startswith("cat_"))
async def schoolkid_choose_category(callback: CallbackQuery, state: FSMContext) -> None:
    role = await get_effective_role(callback.from_user.id)
    if role != "schoolkid":
        await callback.answer("Ставити запитання можуть лише школярі.", show_alert=True)
        return

    try:
        idx = int(callback.data.split("_", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("Некоректна категорія.", show_alert=True)
        return

    categories = await get_categories()
    if idx < 0 or idx >= len(categories):
        await callback.answer("Категорію не знайдено.", show_alert=True)
        return

    category = categories[idx]
    await state.update_data(category=category)
    await state.set_state(SchoolkidState.waiting_for_question)

    # ФВ-2.2: візуально позначаємо обрану категорію та просимо ввести запитання (9.2)
    try:
        await callback.message.edit_reply_markup(
            reply_markup=get_categories_keyboard(categories, selected=category)
        )
    except Exception:
        pass

    await callback.message.answer(
        f"Категорія: {category} ✅\n"
        "Тепер напиши своє запитання одним повідомленням.\n"
        "• тільки текст;\n"
        "• одне запитання — одна тема."
    )
    await callback.answer()


@router.callback_query(F.data.startswith("clarify_q_"))
async def schoolkid_start_clarification(callback: CallbackQuery, state: FSMContext) -> None:
    role = await get_effective_role(callback.from_user.id)
    if role != "schoolkid":
        await callback.answer("Ця дія недоступна.", show_alert=True)
        return

    try:
        q_id = int(callback.data.split("_")[2])
    except (ValueError, IndexError):
        await callback.answer("Некоректний запит.", show_alert=True)
        return

    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT schoolkid_id, status FROM questions WHERE id = ?", (q_id,)
        ) as cursor:
            row = await cursor.fetchone()

    if not row or row[0] != callback.from_user.id or row[1] != "Потребує уточнення":
        await callback.answer("Це запитання вже не потребує уточнення.", show_alert=True)
        return

    await state.update_data(clarify_q_id=q_id)
    await state.set_state(SchoolkidState.waiting_for_clarification)
    await callback.message.answer(
        f"Надішли виправлений текст для запитання №{q_id} одним повідомленням."
    )
    await callback.answer()


def _validate_question_text(message: Message) -> tuple[str | None, str | None]:
    if not message.text or not message.text.strip():
        return None, "Бот приймає лише текстові повідомлення. Напиши, будь ласка, текстом."
    return message.text.strip(), None


@router.message(SchoolkidState.waiting_for_nickname)
async def schoolkid_save_nickname(message: Message, state: FSMContext) -> None:
    if not message.text or not message.text.strip():
        await message.answer("Напиши, будь ласка, свій нік текстом.")
        return

    nickname = message.text.strip()
    if len(nickname) > 100:
        await message.answer("Нік не має перевищувати 100 символів.")
        return

    await update_user_nickname(message.from_user.id, nickname)
    await state.clear()
    await message.answer(
        f"Чудово, {nickname}! Акаунт школяра зареєстровано ✅\n"
        "Тепер ти можеш поставити запитання студентам. Тисни «Поставити питання» внизу 👇",
        reply_markup=get_schoolkid_keyboard(),
    )


@router.message(SchoolkidState.waiting_for_question)
async def schoolkid_receive_question(message: Message, state: FSMContext) -> None:
    role = await get_effective_role(message.from_user.id)
    if role != "schoolkid":
        await state.clear()
        await message.answer("Ставити запитання можуть лише школярі.")
        return

    text, error = _validate_question_text(message)
    if error:
        await message.answer(error)
        return

    user_id = message.from_user.id
    data = await state.get_data()
    category = data.get("category")
    if not category:
        await state.clear()
        await message.answer("Будь ласка, спочатку обери категорію через «Поставити питання».")
        return

    now = utc_now().isoformat()
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "INSERT INTO questions (schoolkid_id, category, text, status, created_at) "
            "VALUES (?, ?, ?, 'Очікує перевірки', ?)",
            (user_id, category, text, now),
        ) as cursor:
            q_id = cursor.lastrowid
        await db.commit()

    await state.clear()
    await message.answer(
        f"Запитання №{q_id} отримано! Зараз його перевіряє модератор.",
        reply_markup=get_schoolkid_keyboard(),
    )
    await notify_moderators_question(message.bot, q_id, category, text)


@router.message(SchoolkidState.waiting_for_clarification)
async def schoolkid_receive_clarification(message: Message, state: FSMContext) -> None:
    role = await get_effective_role(message.from_user.id)
    if role != "schoolkid":
        await state.clear()
        return

    text, error = _validate_question_text(message)
    if error:
        await message.answer(error)
        return

    data = await state.get_data()
    q_id = data.get("clarify_q_id")
    user_id = message.from_user.id

    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT category, status FROM questions WHERE id = ? AND schoolkid_id = ?",
            (q_id, user_id),
        ) as cursor:
            row = await cursor.fetchone()

        if not row or row[1] != "Потребує уточнення":
            await state.clear()
            await message.answer("Це запитання вже не очікує уточнення.")
            return

        category = row[0]
        await db.execute(
            "UPDATE questions SET text = ?, status = 'Очікує перевірки', moderator_comment = NULL WHERE id = ?",
            (text, q_id),
        )
        await db.commit()

    await state.clear()
    await message.answer(
        f"Запитання №{q_id} отримано! Зараз його перевіряє модератор.",
        reply_markup=get_schoolkid_keyboard(),
    )
    await notify_moderators_question(message.bot, q_id, category, text)
