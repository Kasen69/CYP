from aiogram import F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from config import ADMIN_IDS
from database import get_effective_role, get_user, update_user_role
from handlers.student import StudentState
from keyboards.inline import get_start_keyboard
from keyboards.reply import (
    get_admin_keyboard,
    get_moderator_keyboard,
    get_schoolkid_keyboard,
    get_student_keyboard,
)
from services.workflow import get_rules_text

router = Router()

GREETING_TEXT = (
    "Привіт! 👋\n"
    "Це UniBridge — проєкт Чернівецького молодіжного парламенту.\n"
    "Тут школярі можуть поставити запитання справжнім студентам: про НМТ і вступ, гуртожиток, навчання та студентське життя. "
    "А студенти — поділитися своїм досвідом і допомогти тим, хто тільки готується вступати.\n"
    "Хто ти?"
)


@router.message(Command("start"), StateFilter("*"))
async def cmd_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    user_id = message.from_user.id

    # ФВ-1.4 / НФВ-7: Адміністратор за списком ADMIN_IDS
    if user_id in ADMIN_IDS:
        await update_user_role(user_id, "admin")
        await message.answer(
            "Вітаю, адміністраторе! Обери розділ у меню нижче.",
            reply_markup=get_admin_keyboard(),
        )
        return

    user = await get_user(user_id)
    role = user["role"] if user else None

    if role == "moderator":
        await message.answer(
            "Вітаю, модераторе! Обери розділ у меню нижче.",
            reply_markup=get_moderator_keyboard(),
        )
        return

    if role == "schoolkid":
        await message.answer(
            "Чудово! Тепер ти можеш поставити запитання студентам. Тисни «Поставити питання» внизу 👇",
            reply_markup=get_schoolkid_keyboard(),
        )
        return

    if role == "student":
        if user and user.get("student_name") and user.get("categories"):
            await message.answer(
                "З поверненням! Коли з’явиться запитання з твоєї категорії, бот надішле його тобі.",
                reply_markup=get_student_keyboard(),
            )
        else:
            await state.set_state(StudentState.waiting_for_name)
            await message.answer(
                "Привіт, студенте! 🎓 Дякуємо, що хочеш допомагати школярам.\n"
                "Давай налаштуємо твій профіль. Напиши ім’я, яке бачитимуть школярі."
            )
        return

    # ФВ-1.1, ФВ-1.2, Додаток А 9.1
    await message.answer(GREETING_TEXT, reply_markup=get_start_keyboard())


@router.callback_query(F.data == "role_schoolkid")
async def choose_schoolkid(callback: CallbackQuery, state: FSMContext) -> None:
    user_id = callback.from_user.id
    role = await get_effective_role(user_id)
    if role in ("admin", "moderator"):
        await callback.answer("Ця кнопка недоступна для твоєї ролі.", show_alert=True)
        return

    await state.clear()
    await update_user_role(user_id, "schoolkid")
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await callback.message.answer(
        "Чудово! Тепер ти можеш поставити запитання студентам. Тисни «Поставити питання» внизу 👇",
        reply_markup=get_schoolkid_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data == "role_student")
async def choose_student(callback: CallbackQuery, state: FSMContext) -> None:
    user_id = callback.from_user.id
    role = await get_effective_role(user_id)
    if role in ("admin", "moderator"):
        await callback.answer("Ця кнопка недоступна для твоєї ролі.", show_alert=True)
        return

    await update_user_role(user_id, "student")
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass

    user = await get_user(user_id)
    if user and user.get("student_name") and user.get("categories"):
        await state.clear()
        await callback.message.answer(
            "Профіль уже налаштовано ✅\nКоли з’явиться запитання з твоєї категорії, бот надішле його тобі.",
            reply_markup=get_student_keyboard(),
        )
    else:
        await state.set_state(StudentState.waiting_for_name)
        await callback.message.answer(
            "Привіт, студенте! 🎓 Дякуємо, що хочеш допомагати школярам.\n"
            "Давай налаштуємо твій профіль. Напиши ім’я, яке бачитимуть школярі."
        )
    await callback.answer()


@router.message(F.text == "Правила", StateFilter("*"))
async def show_rules_message(message: Message) -> None:
    role = await get_effective_role(message.from_user.id)
    # Матриця прав 3.2: школяр, студент, адміністратор
    if role not in ("schoolkid", "student", "admin"):
        await message.answer("Перегляд правил доступний школярам, студентам та адміністраторам.")
        return
    text = await get_rules_text(role)
    await message.answer(text)
