import aiosqlite
from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import ADMIN_IDS, DB_NAME
from database import (
    delete_pending_account,
    delete_user_data,
    find_user_by_identifier,
    get_categories,
    get_int_setting,
    get_or_create_user,
    get_pending_accounts,
    get_setting,
    get_user,
    set_categories,
    set_setting,
    set_user_blocked,
    update_user_nickname,
    update_user_role,
    upsert_pending_account,
)
from keyboards.reply import get_moderator_keyboard, get_schoolkid_keyboard, get_student_keyboard

router = Router()


class AdminState(StatesGroup):
    waiting_for_new_mod_id = State()
    waiting_for_reg_nick = State()
    waiting_for_new_category = State()
    waiting_for_setting_value = State()


def _is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


def _cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="❌ Скасувати", callback_data="adm_cancel_state")]]
    )


@router.callback_query(F.data == "adm_cancel_state")
async def admin_cancel_state(callback: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    await state.clear()
    await callback.message.edit_text("Дію скасовано ✅")
    await callback.answer()


# =====================================================================
# ГОЛОВНІ ПУНКТИ МЕНЮ (обов'язково вище за AdminState-обробники!)
# =====================================================================

@router.message(F.text == "Статистика", StateFilter("*"))
async def admin_stats(message: Message, state: FSMContext) -> None:
    await state.clear()
    if not _is_admin(message.from_user.id):
        await message.answer("Доступ заборонено.")
        return

    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT COUNT(*) FROM users WHERE role = 'schoolkid'") as c:
            schoolkids = (await c.fetchone())[0]
        async with db.execute("SELECT COUNT(*) FROM users WHERE role = 'student'") as c:
            students = (await c.fetchone())[0]
        async with db.execute("SELECT COUNT(*) FROM questions") as c:
            total_q = (await c.fetchone())[0]
        async with db.execute(
            """
            SELECT COUNT(*) FROM questions
            WHERE approved_at IS NOT NULL
               OR status IN ('Схвалено', 'Передано студентам', 'Очікує відповіді', 'Отримано відповідь', 'Завершено без відповіді')
            """
        ) as c:
            app_q = (await c.fetchone())[0]
        async with db.execute("SELECT COUNT(*) FROM questions WHERE status = 'Відхилено'") as c:
            rej_q = (await c.fetchone())[0]
        async with db.execute(
            "SELECT COUNT(*) FROM answers WHERE status IN ('Схвалена', 'Надіслана школяру')"
        ) as c:
            app_ans = (await c.fetchone())[0]
        async with db.execute(
            "SELECT COUNT(*) FROM questions WHERE status = 'Завершено без відповіді'"
        ) as c:
            no_ans = (await c.fetchone())[0]

    await message.answer(
        f"📊 Статистика UniBridge\n"
        f"Школярів: {schoolkids}\n"
        f"Студентів: {students}\n"
        f"Отримано запитань: {total_q}\n"
        f"Схвалено: {app_q}\n"
        f"Відхилено: {rej_q}\n"
        f"Надіслано відповідей: {app_ans}\n"
        f"Без відповіді: {no_ans}"
    )


@router.message(F.text == "Користувачі", StateFilter("*"))
async def admin_users_list(message: Message, state: FSMContext) -> None:
    await state.clear()
    if not _is_admin(message.from_user.id):
        await message.answer("Доступ заборонено.")
        return
    text, kb = await _build_users_page(0)
    await message.answer(text, reply_markup=kb)


@router.message(F.text == "Керування модераторами", StateFilter("*"))
async def admin_mods_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    if not _is_admin(message.from_user.id):
        await message.answer("Доступ заборонено.")
        return
    text, kb = await _build_mods_menu()
    await message.answer(text, reply_markup=kb)


@router.message(F.text == "Налаштування", StateFilter("*"))
async def admin_settings_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    if not _is_admin(message.from_user.id):
        await message.answer("Доступ заборонено.")
        return
    text, kb = await _build_settings_menu()
    await message.answer(text, reply_markup=kb)


# =====================================================================
# КОРИСТУВАЧІ ТА РЕЄСТРАЦІЯ АКАУНТІВ (ФВ-6.3, НФВ-4)
# =====================================================================

async def _build_users_page(page: int = 0) -> tuple[str, InlineKeyboardMarkup]:
    page_size = 10
    offset = page * page_size
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT COUNT(*) FROM users") as c:
            total = (await c.fetchone())[0]
        async with db.execute(
            """
            SELECT user_id, username, full_name, role, nickname, student_name, is_blocked
            FROM users
            ORDER BY created_at DESC
            LIMIT ? OFFSET ?
            """,
            (page_size, offset),
        ) as cursor:
            rows = await cursor.fetchall()

    pending = await get_pending_accounts()
    buttons = [
        [InlineKeyboardButton(text="➕ Зареєструвати акаунт", callback_data="adm_reg_account")]
    ]
    if pending:
        buttons.append(
            [InlineKeyboardButton(text=f"⏳ Очікують входу ({len(pending)})", callback_data="adm_pending_list")]
        )

    for uid, username, full_name, role, nick, st_name, blocked in rows:
        label_name = nick or st_name or full_name or (f"@{username}" if username else str(uid))
        role_label = role or "без ролі"
        ban_mark = " 🚫" if blocked else ""
        buttons.append(
            [
                InlineKeyboardButton(
                    text=f"{label_name} [{role_label}]{ban_mark}",
                    callback_data=f"adm_user_{uid}",
                )
            ]
        )

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"adm_users_page_{page - 1}"))
    if offset + page_size < total:
        nav.append(InlineKeyboardButton(text="Далі ➡️", callback_data=f"adm_users_page_{page + 1}"))
    if nav:
        buttons.append(nav)

    header = f"👥 Користувачі (всього: {total}):" if rows else "Користувачів у боті ще немає."
    return header, InlineKeyboardMarkup(inline_keyboard=buttons)


@router.callback_query(F.data.startswith("adm_users_page_"))
async def admin_users_paginate(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    page = int(callback.data.split("_")[3])
    text, kb = await _build_users_page(page)
    await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data == "adm_pending_list")
async def admin_pending_list(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    pending = await get_pending_accounts()
    if not pending:
        text, kb = await _build_users_page(0)
        await callback.message.edit_text(text, reply_markup=kb)
        await callback.answer("Немає очікуючих акаунтів.")
        return

    buttons = [
        [
            InlineKeyboardButton(
                text=f"❌ {p['nickname']} (@{p['username']}) [{p['role']}]",
                callback_data=f"adm_pending_del_{p['id']}",
            )
        ]
        for p in pending
    ]
    buttons.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="adm_users_page_0")])
    await callback.message.edit_text(
        "⏳ Попередньо зареєстровані акаунти (активуються при першому /start користувача):\nНатисни, щоб видалити:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm_pending_del_"))
async def admin_pending_delete(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    pid = int(callback.data.split("_")[3])
    await delete_pending_account(pid)
    await callback.answer("Видалено.")
    await admin_pending_list(callback)


@router.callback_query(F.data == "adm_reg_account")
async def admin_register_account_prompt(callback: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    await state.set_state(AdminState.waiting_for_reg_nick)
    await callback.message.answer(
        "Введи нік користувача (@username або Telegram ID).\n"
        "Якщо вкажеш @username, акаунт автоматично прив’яжеться, коли людина натисне /start.",
        reply_markup=_cancel_kb(),
    )
    await callback.answer()


@router.message(AdminState.waiting_for_reg_nick)
async def admin_register_account_nick(message: Message, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        await state.clear()
        return
    raw = (message.text or "").strip()
    if not raw or len(raw) > 100:
        await message.answer("Введи коректний нік, @username або Telegram ID.", reply_markup=_cancel_kb())
        return

    await state.update_data(reg_identifier=raw)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🎒 Школяр", callback_data="adm_reg_role_schoolkid"),
                InlineKeyboardButton(text="🎓 Студент", callback_data="adm_reg_role_student"),
            ],
            [InlineKeyboardButton(text="🛡 Модератор", callback_data="adm_reg_role_moderator")],
            [InlineKeyboardButton(text="❌ Скасувати", callback_data="adm_cancel_state")],
        ]
    )
    await message.answer(f"Обери роль для «{raw}»:", reply_markup=kb)


async def _notify_assigned_role(bot, user_id: int, role: str, nickname: str | None = None) -> None:
    try:
        if role == "moderator":
            await bot.send_message(
                user_id,
                "Тебе призначено модератором UniBridge. Тепер тобі надходитимуть запитання і відповіді на перевірку.",
                reply_markup=get_moderator_keyboard(),
            )
        elif role == "schoolkid":
            await bot.send_message(
                user_id,
                f"Твій акаунт ({nickname or 'школяр'}) активовано з роллю «Школяр» ✅",
                reply_markup=get_schoolkid_keyboard(),
            )
        elif role == "student":
            await bot.send_message(
                user_id,
                f"Твій акаунт ({nickname or 'студент'}) активовано з роллю «Студент» ✅ Натисни /start, щоб обрати категорії.",
                reply_markup=get_student_keyboard(),
            )
    except Exception:
        pass


@router.callback_query(F.data.startswith("adm_reg_role_"))
async def admin_register_account_role(callback: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return

    chosen_role = callback.data.removeprefix("adm_reg_role_")
    if chosen_role not in ("schoolkid", "student", "moderator"):
        await callback.answer("Некоректна роль.", show_alert=True)
        return

    data = await state.get_data()
    raw = data.get("reg_identifier", "").strip()
    if not raw:
        await state.clear()
        await callback.answer("Сесія реєстрації застаріла. Спробуй ще раз.", show_alert=True)
        return

    existing = await find_user_by_identifier(raw)
    await state.clear()

    if existing:
        uid = existing["user_id"]
        if uid in ADMIN_IDS:
            await callback.message.edit_text("Цей користувач уже є адміністратором у конфігурації.")
            await callback.answer()
            return
        nick = existing.get("nickname") or raw.lstrip("@")
        await update_user_role(uid, chosen_role)
        await update_user_nickname(uid, nick)
        await _notify_assigned_role(callback.bot, uid, chosen_role, nick)
        await callback.message.edit_text(
            f"Користувача {nick} (ID: {uid}) оновлено з роллю «{chosen_role}» ✅"
        )
        await callback.answer()
        return

    if raw.isdigit():
        uid = int(raw)
        if uid in ADMIN_IDS:
            await callback.message.edit_text("Цей користувач уже є адміністратором у конфігурації.")
            await callback.answer()
            return
        await get_or_create_user(uid, None, None)
        await update_user_role(uid, chosen_role)
        await update_user_nickname(uid, raw)
        await _notify_assigned_role(callback.bot, uid, chosen_role, raw)
        await callback.message.edit_text(
            f"Акаунт (ID: {uid}) зареєстровано з роллю «{chosen_role}» ✅"
        )
        await callback.answer()
        return

    clean_nick = raw.lstrip("@").strip()
    await upsert_pending_account(clean_nick, clean_nick, chosen_role)
    await callback.message.edit_text(
        f"Акаунт «{clean_nick}» (@{clean_nick}) зареєстровано з роллю «{chosen_role}» ✅\n"
        "Роль і нік автоматично активуються, коли користувач натисне /start у боті."
    )
    await callback.answer()


def _format_user_card(user: dict) -> tuple[str, InlineKeyboardMarkup]:
    uid = user["user_id"]
    role = "admin" if uid in ADMIN_IDS else (user["role"] or "не обрано")
    blocked = bool(user["is_blocked"])
    lines = [
        f"👤 Користувач {uid}",
        f"Нік: {user.get('nickname') or '—'}",
        f"Ім’я в Telegram: {user.get('full_name') or '—'}",
        f"Username: @{user['username']}" if user.get("username") else "Username: —",
        f"Роль: {role}",
        f"Статус: {'Заблокований 🚫' if blocked else 'Активний ✅'}",
    ]
    if role == "student" or user.get("student_name"):
        lines.append(f"Ім’я студента: {user.get('student_name') or '—'}")
        lines.append(f"Категорії: {user.get('categories') or '—'}")

    rows = []
    if uid not in ADMIN_IDS:
        block_btn_text = "🔓 Розблокувати" if blocked else "🔒 Заблокувати"
        rows.append([InlineKeyboardButton(text="🔄 Змінити роль", callback_data=f"adm_set_role_{uid}")])
        rows.append([InlineKeyboardButton(text=block_btn_text, callback_data=f"adm_toggle_block_{uid}")])
        rows.append([InlineKeyboardButton(text="🗑 Видалити дані", callback_data=f"adm_del_user_{uid}")])
    rows.append([InlineKeyboardButton(text="⬅️ До списку", callback_data="adm_users_page_0")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data.startswith("adm_user_"))
async def admin_user_detail(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    uid = int(callback.data.split("_")[2])
    user = await get_user(uid)
    if not user:
        await callback.answer("Користувача не знайдено.", show_alert=True)
        return
    text, kb = _format_user_card(user)
    await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("adm_set_role_"))
async def admin_user_role_menu(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    uid = int(callback.data.split("_")[3])
    if uid in ADMIN_IDS:
        await callback.answer("Роль адміністратора задається в конфігурації.", show_alert=True)
        return
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🎒 Школяр", callback_data=f"adm_chrole_{uid}_schoolkid"),
                InlineKeyboardButton(text="🎓 Студент", callback_data=f"adm_chrole_{uid}_student"),
            ],
            [
                InlineKeyboardButton(text="🛡 Модератор", callback_data=f"adm_chrole_{uid}_moderator"),
                InlineKeyboardButton(text="Скинути роль", callback_data=f"adm_chrole_{uid}_none"),
            ],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data=f"adm_user_{uid}")],
        ]
    )
    await callback.message.edit_text(f"Обери нову роль для користувача {uid}:", reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("adm_chrole_"))
async def admin_user_role_apply(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    parts = callback.data.split("_")
    uid = int(parts[2])
    new_role = None if parts[3] == "none" else parts[3]
    await update_user_role(uid, new_role)
    user = await get_user(uid)
    if new_role:
        await _notify_assigned_role(callback.bot, uid, new_role, user.get("nickname") if user else None)
    text, kb = _format_user_card(user)
    await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer("Роль оновлено ✅")


@router.callback_query(F.data.startswith("adm_toggle_block_"))
async def admin_toggle_block(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    uid = int(callback.data.split("_")[3])
    if uid in ADMIN_IDS:
        await callback.answer("Адміністратора не можна заблокувати.", show_alert=True)
        return
    user = await get_user(uid)
    if not user:
        await callback.answer("Користувача не знайдено.", show_alert=True)
        return

    new_blocked = not bool(user["is_blocked"])
    await set_user_blocked(uid, new_blocked)
    user = await get_user(uid)
    text, kb = _format_user_card(user)
    await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer("Статус оновлено.")


@router.callback_query(F.data.startswith("adm_del_user_"))
async def admin_delete_user_confirm(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    uid = int(callback.data.split("_")[3])
    if uid in ADMIN_IDS:
        await callback.answer("Адміністратора видалити не можна.", show_alert=True)
        return
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Підтвердити видалення", callback_data=f"adm_del_confirm_{uid}"),
                InlineKeyboardButton(text="Скасувати", callback_data=f"adm_user_{uid}"),
            ]
        ]
    )
    await callback.message.edit_text(
        f"Видалити всі персональні дані, запитання й відповіді користувача {uid}?",
        reply_markup=kb,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm_del_confirm_"))
async def admin_delete_user_execute(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    uid = int(callback.data.split("_")[3])
    await delete_user_data(uid)
    text, kb = await _build_users_page(0)
    await callback.message.edit_text(f"Дані користувача {uid} видалено ✅\n\n{text}", reply_markup=kb)
    await callback.answer()


# =====================================================================
# КЕРУВАННЯ МОДЕРАТОРАМИ (ФВ-6.4)
# =====================================================================

async def _build_mods_menu() -> tuple[str, InlineKeyboardMarkup]:
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT user_id, username, full_name, nickname FROM users WHERE role = 'moderator'"
        ) as c:
            mods = await c.fetchall()

    pending_mods = [p for p in await get_pending_accounts() if p["role"] == "moderator"]

    lines = ["🛡 Керування модераторами\n"]
    if mods:
        lines.append("Поточні модератори:")
        for uid, uname, fname, nick in mods:
            tag = f"@{uname}" if uname else (nick or fname or "")
            lines.append(f"• {uid} ({tag})")
    else:
        lines.append("Модераторів ще не призначено.")

    if pending_mods:
        lines.append("\nОчікують входу в бот:")
        for p in pending_mods:
            lines.append(f"• @{p['username']} ({p['nickname']})")

    buttons = [
        [InlineKeyboardButton(text="➕ Призначити модератора", callback_data="adm_mod_add")],
        [InlineKeyboardButton(text="➖ Зняти модератора", callback_data="adm_mod_remove_list")],
        [InlineKeyboardButton(text="📜 Дії модераторів", callback_data="adm_mod_logs")],
        [InlineKeyboardButton(text="⚠️ Порушення", callback_data="adm_mod_reports")],
    ]
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


@router.callback_query(F.data == "adm_mods_back")
async def admin_mods_back(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    text, kb = await _build_mods_menu()
    await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data == "adm_mod_add")
async def admin_mod_add_prompt(callback: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    await state.set_state(AdminState.waiting_for_new_mod_id)
    await callback.message.answer(
        "Введи Telegram ID або @username / нік користувача, якого потрібно призначити модератором\n"
        "(для скасування натисни кнопку нижче або /cancel):",
        reply_markup=_cancel_kb(),
    )
    await callback.answer()


@router.callback_query(F.data == "adm_mod_remove_list")
async def admin_mod_remove_list(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT user_id, username, full_name, nickname FROM users WHERE role = 'moderator'"
        ) as c:
            mods = await c.fetchall()

    if not mods:
        await callback.answer("Немає активних модераторів.", show_alert=True)
        return

    buttons = [
        [
            InlineKeyboardButton(
                text=f"Зняти: {uid} ({f'@{uname}' if uname else (nick or fname or '')})",
                callback_data=f"adm_mod_rm_{uid}",
            )
        ]
        for uid, uname, fname, nick in mods
    ]
    buttons.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="adm_mods_back")])
    await callback.message.edit_text(
        "Обери модератора, з якого потрібно зняти права:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm_mod_rm_"))
async def admin_mod_remove_execute(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    uid = int(callback.data.split("_")[3])
    await update_user_role(uid, None)

    try:
        await callback.bot.send_message(
            uid,
            "Твої права модератора знято. Дякуємо за допомогу проєкту!",
        )
    except Exception:
        pass

    text, kb = await _build_mods_menu()
    await callback.message.edit_text(f"Права модератора {uid} знято ✅\n\n{text}", reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data == "adm_mod_logs")
async def admin_mod_logs(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            """
            SELECT moderator_id, target_type, target_id, action, comment, created_at
            FROM moderation_logs
            ORDER BY id DESC
            LIMIT 15
            """
        ) as c:
            rows = await c.fetchall()

    if not rows:
        text = "Історія дій модераторів порожня."
    else:
        lines = ["📜 Останні дії модераторів:\n"]
        for mod_id, t_type, t_id, action, comment, ts in rows:
            c_part = f" ({comment[:40]})" if comment else ""
            lines.append(f"• {ts[:16]} | mod {mod_id}: {action} {t_type} №{t_id}{c_part}")
        text = "\n".join(lines)

    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад", callback_data="adm_mods_back")]]
    )
    await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data == "adm_mod_reports")
async def admin_mod_reports(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            """
            SELECT id, reporter_id, target_type, target_id, offender_id, reason, created_at
            FROM violation_reports
            ORDER BY id DESC
            LIMIT 10
            """
        ) as c:
            rows = await c.fetchall()

    if not rows:
        text = "Повідомлень про порушення немає."
    else:
        lines = ["⚠️ Останні повідомлення про порушення:\n"]
        for r_id, rep_id, t_type, t_id, off_id, reason, ts in rows:
            lines.append(
                f"• #{r_id} ({ts[:16]}) mod {rep_id} -> {t_type} №{t_id} (user {off_id}): {reason}"
            )
        text = "\n".join(lines)

    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад", callback_data="adm_mods_back")]]
    )
    await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer()


# =====================================================================
# НАЛАШТУВАННЯ (ФВ-6.6)
# =====================================================================

async def _build_settings_menu() -> tuple[str, InlineKeyboardMarkup]:
    cats = await get_categories()
    max_q = await get_int_setting("max_questions_per_day", 5)
    cooldown = await get_int_setting("question_cooldown_seconds", 60)
    redist_h = await get_int_setting("redistribution_hours", 24)
    wait_d = await get_int_setting("wait_days", 5)

    text = (
        "⚙️ Налаштування UniBridge\n\n"
        f"• Категорії: {', '.join(cats)}\n"
        f"• Ліміт запитань на добу: {max_q}\n"
        f"• Інтервал між запитаннями: {cooldown} сек\n"
        f"• Перерозподіл без відповіді через: {redist_h} год\n"
        f"• Термін очікування відповіді: {wait_d} дн."
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🏷 Категорії", callback_data="adm_set_cats")],
            [
                InlineKeyboardButton(text="📊 Ліміт/добу", callback_data="adm_set_key_max_questions_per_day"),
                InlineKeyboardButton(text="⏱ Інтервал (сек)", callback_data="adm_set_key_question_cooldown_seconds"),
            ],
            [
                InlineKeyboardButton(text="🔄 Перерозподіл (год)", callback_data="adm_set_key_redistribution_hours"),
                InlineKeyboardButton(text="⏳ Очікування (днів)", callback_data="adm_set_key_wait_days"),
            ],
            [InlineKeyboardButton(text="📜 Правила (школярі)", callback_data="adm_set_key_rules_schoolkid")],
            [InlineKeyboardButton(text="📜 Правила (студенти)", callback_data="adm_set_key_rules_student")],
            [InlineKeyboardButton(text="🔒 Текст обробки даних", callback_data="adm_set_key_rules_data")],
        ]
    )
    return text, kb


@router.callback_query(F.data == "adm_set_back")
async def admin_settings_back(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    text, kb = await _build_settings_menu()
    await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data == "adm_set_cats")
async def admin_categories_menu(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    cats = await get_categories()
    buttons = [
        [InlineKeyboardButton(text=f"❌ Видалити «{cat}»", callback_data=f"adm_cat_del_{idx}")]
        for idx, cat in enumerate(cats)
    ]
    buttons.append([InlineKeyboardButton(text="➕ Додати категорію", callback_data="adm_cat_add")])
    buttons.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="adm_set_back")])
    await callback.message.edit_text(
        "🏷 Керування категоріями:\n" + "\n".join(f"• {c}" for c in cats),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )
    await callback.answer()


@router.callback_query(F.data == "adm_cat_add")
async def admin_cat_add_prompt(callback: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    await state.set_state(AdminState.waiting_for_new_category)
    await callback.message.answer("Введи назву нової категорії:", reply_markup=_cancel_kb())
    await callback.answer()


@router.callback_query(F.data.startswith("adm_cat_del_"))
async def admin_cat_delete(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    idx = int(callback.data.split("_")[3])
    cats = await get_categories()
    if len(cats) <= 1:
        await callback.answer("Повинна залишатися хоча б одна категорія.", show_alert=True)
        return
    if idx < 0 or idx >= len(cats):
        await callback.answer("Категорію не знайдено.", show_alert=True)
        return
    removed = cats.pop(idx)
    await set_categories(cats)
    await callback.answer(f"Категорію «{removed}» видалено.")
    await admin_categories_menu(callback)


SETTING_PROMPTS = {
    "max_questions_per_day": ("Ліміт запитань на добу (число >= 1):", True),
    "question_cooldown_seconds": ("Інтервал між запитаннями в секундах (число >= 0):", True),
    "redistribution_hours": ("Час перерозподілу запитання без відповіді в годинах (число >= 1):", True),
    "wait_days": ("Термін очікування відповіді в днях (число >= 1):", True),
    "rules_schoolkid": ("Новий текст правил для школярів:", False),
    "rules_student": ("Новий текст правил для студентів:", False),
    "rules_data": ("Новий текст про обробку персональних даних:", False),
}


@router.callback_query(F.data.startswith("adm_set_key_"))
async def admin_setting_edit_prompt(callback: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    key = callback.data.removeprefix("adm_set_key_")
    if key not in SETTING_PROMPTS:
        await callback.answer("Невідомий параметр.", show_alert=True)
        return

    prompt_text, is_int = SETTING_PROMPTS[key]
    current = await get_setting(key, "")
    await state.update_data(setting_key=key, is_int=is_int)
    await state.set_state(AdminState.waiting_for_setting_value)
    await callback.message.answer(f"Поточне значення:\n{current}\n\n{prompt_text}", reply_markup=_cancel_kb())
    await callback.answer()


# =====================================================================
# ТЕКСТОВІ FSM-ОБРОБНИКИ (завжди в кінці роутера, після меню!)
# =====================================================================

@router.message(AdminState.waiting_for_new_mod_id)
async def admin_mod_add_execute(message: Message, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        await state.clear()
        return

    raw = (message.text or "").strip()
    if not raw:
        await message.answer("Введи Telegram ID або @username користувача.", reply_markup=_cancel_kb())
        return

    existing = await find_user_by_identifier(raw)
    if existing:
        target_id = existing["user_id"]
        if target_id in ADMIN_IDS:
            await state.clear()
            await message.answer("Цей користувач уже є адміністратором у конфігурації.")
            return
        await update_user_role(target_id, "moderator")
        await state.clear()
        await _notify_assigned_role(message.bot, target_id, "moderator", existing.get("nickname"))
        await message.answer(f"Користувача {target_id} ({raw}) призначено модератором ✅")
        return

    if raw.isdigit():
        target_id = int(raw)
        if target_id in ADMIN_IDS:
            await state.clear()
            await message.answer("Цей користувач уже є адміністратором у конфігурації.")
            return
        await get_or_create_user(target_id, None, None)
        await update_user_role(target_id, "moderator")
        await state.clear()
        await _notify_assigned_role(message.bot, target_id, "moderator")
        await message.answer(f"Користувача {target_id} призначено модератором ✅")
        return

    clean_nick = raw.lstrip("@").strip()
    await upsert_pending_account(clean_nick, clean_nick, "moderator")
    await state.clear()
    await message.answer(
        f"Акаунт @{clean_nick} додано як модератора ✅\n"
        "Права модератора активуються автоматично, коли користувач натисне /start у боті."
    )


@router.message(AdminState.waiting_for_new_category)
async def admin_cat_add_execute(message: Message, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        await state.clear()
        return
    name = (message.text or "").strip()
    if not name or len(name) > 50:
        await message.answer("Назва категорії має бути від 1 до 50 символів.", reply_markup=_cancel_kb())
        return

    cats = await get_categories()
    if name in cats:
        await message.answer("Така категорія вже існує.", reply_markup=_cancel_kb())
        return

    cats.append(name)
    await set_categories(cats)
    await state.clear()
    await message.answer(f"Категорію «{name}» додано ✅")


@router.message(AdminState.waiting_for_setting_value)
async def admin_setting_edit_save(message: Message, state: FSMContext) -> None:
    if not _is_admin(message.from_user.id):
        await state.clear()
        return

    if not message.text or not message.text.strip():
        await message.answer("Введи нове значення текстом.", reply_markup=_cancel_kb())
        return

    val = message.text.strip()
    data = await state.get_data()
    key = data.get("setting_key")
    is_int = data.get("is_int", False)

    if is_int:
        if not val.isdigit():
            await message.answer("Потрібно ввести ціле невід’ємне число.", reply_markup=_cancel_kb())
            return
        num = int(val)
        if key != "question_cooldown_seconds" and num < 1:
            await message.answer("Значення має бути >= 1.", reply_markup=_cancel_kb())
            return

    await set_setting(key, val)
    await state.clear()
    text, kb = await _build_settings_menu()
    await message.answer(f"Налаштування оновлено ✅\n\n{text}", reply_markup=kb)
