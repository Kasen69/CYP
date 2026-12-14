from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app import config
from app.database import get_categories, get_effective_role, get_user, update_user_role
from app.handlers.schoolkid import SchoolkidState
from app.handlers.student import StudentState
from app.keyboards.inline import get_categories_with_done_keyboard, get_start_keyboard
from app.keyboards.reply import (
    get_admin_keyboard,
    get_moderator_keyboard,
    get_schoolkid_keyboard,
    get_student_keyboard,
    keyboard_for_role,
)
from app.services.workflow import get_rules_text
from app.texts import GREETING_TEXT

router = Router()


@router.message(Command("start"), StateFilter("*"))
async def cmd_start(message: Message, state: FSMContext) -> None:
    """Handle /start and route users according to their configured or selected role."""
    await state.clear()
    user_id = message.from_user.id

    if user_id in config.ADMIN_IDS:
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
        nick = user.get("nickname") if user else None
        if not nick:
            await state.set_state(SchoolkidState.waiting_for_nickname)
            await message.answer(
                "Акаунт школяра активовано! Напиши свій нік (ім’я), який буде вказано у твоєму профілі:"
            )
            return
        await message.answer(
            f"Чудово, {nick}! Тепер ти можеш поставити запитання студентам. Тисни «Поставити питання» внизу 👇",
            reply_markup=get_schoolkid_keyboard(),
        )
        return

    if role == "student":
        st_name = (user.get("student_name") or user.get("nickname")) if user else None
        if st_name and user.get("categories"):
            await message.answer(
                "З поверненням! Коли з’явиться запитання з твоєї категорії, бот надішле його тобі.",
                reply_markup=get_student_keyboard(),
            )
        elif st_name:
            categories = await get_categories()
            await state.update_data(name=st_name, selected_cats=[], is_onboarding=True)
            await state.set_state(StudentState.waiting_for_categories)
            await message.answer(
                f"Приємно познайомитися, {st_name}!\n"
                "Обери категорії, в яких готовий відповідати на запитання. Можна обрати кілька. Коли закінчиш — натисни «Готово».\n"
                "⚠️ «Гуртожиток» обирай лише тоді, якщо сам жив або живеш у гуртожитку.",
                reply_markup=get_categories_with_done_keyboard(categories, []),
            )
        else:
            await state.set_state(StudentState.waiting_for_name)
            await message.answer(
                "Привіт, студенте! 🎓 Дякуємо, що хочеш допомагати школярам.\n"
                "Давай налаштуємо твій профіль. Напиши свій нік (ім’я), яке бачитимуть школярі."
            )
        return

    await message.answer(GREETING_TEXT, reply_markup=get_start_keyboard())


@router.message(Command("cancel"), StateFilter("*"))
async def cmd_cancel(message: Message, state: FSMContext) -> None:
    """Cancel any active FSM flow and restore the user's role menu."""
    await state.clear()
    role = await get_effective_role(message.from_user.id)
    await message.answer("Поточну дію скасовано ✅", reply_markup=keyboard_for_role(role))


@router.message(Command("help"), StateFilter("*"))
async def cmd_help(message: Message, state: FSMContext) -> None:
    """Display role-aware help instructions."""
    await state.clear()
    role = await get_effective_role(message.from_user.id)
    lines = [
        "ℹ️ Довідка UniBridge",
        "/start — головне меню / реєстрація",
        "/cancel — скасувати поточний ввід",
        "/help — ця довідка",
    ]
    role_hints = {
        "admin": "Роль: Адміністратор. Використовуй меню нижче для модерації, керування користувачами, модераторами й налаштувань.",
        "moderator": "Роль: Модератор. Перевіряй запитання й відповіді через меню нижче.",
        "schoolkid": "Роль: Школяр. Натисни «Поставити питання», щоб надіслати запитання студентам.",
        "student": "Роль: Студент. Налаштуй «Мої категорії» і відповідай на запитання школярів.",
    }
    hint = role_hints.get(
        role or "",
        "Натисни /start, щоб обрати роль (школяр або студент). Роль модератора видається адміністратором окремо.",
    )
    lines.append(f"\n{hint}")
    await message.answer("\n".join(lines), reply_markup=keyboard_for_role(role))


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

    user = await get_user(user_id)
    if user and user.get("nickname"):
        await callback.message.answer(
            "Чудово! Тепер ти можеш поставити запитання студентам. Тисни «Поставити питання» внизу 👇",
            reply_markup=get_schoolkid_keyboard(),
        )
    else:
        await state.set_state(SchoolkidState.waiting_for_nickname)
        await callback.message.answer(
            "Чудово! Напиши свій нік (ім’я), який буде вказано у твоєму профілі:"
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
            "Давай налаштуємо твій профіль. Напиши свій нік (ім’я), яке бачитимуть школярі."
        )
    await callback.answer()


@router.message(F.text == "Правила", StateFilter("*"))
async def show_rules_message(message: Message, state: FSMContext) -> None:
    await state.clear()
    role = await get_effective_role(message.from_user.id)
    if role not in ("schoolkid", "student", "admin"):
        await message.answer("Перегляд правил доступний школярам, студентам та адміністраторам.")
        return
    await message.answer(await get_rules_text(role))
