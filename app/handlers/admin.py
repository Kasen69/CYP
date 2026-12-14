from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app import config
from app.database import (
    delete_pending_account,
    delete_user_data,
    find_user_by_identifier,
    get_categories,
    get_int_setting,
    get_or_create_user,
    get_pending_accounts,
    get_setting,
    get_statistics,
    get_user,
    list_moderation_logs,
    list_moderators,
    list_users_paginated,
    list_violation_reports,
    set_categories,
    set_setting,
    set_user_blocked,
    update_user_nickname,
    update_user_role,
    upsert_pending_account,
)
from app.keyboards.reply import (
    get_moderator_keyboard,
    get_schoolkid_keyboard,
    get_student_keyboard,
)

router = Router()


class AdminState(StatesGroup):
    waiting_for_new_mod_id = State()
    waiting_for_reg_nick = State()
    waiting_for_new_category = State()
    waiting_for_setting_value = State()


SETTING_PROMPTS = {
    "max_questions_per_day": ("Ліміт запитань на добу (число >= 1):", True),
    "question_cooldown_seconds": ("Інтервал між запитаннями в секундах (число >= 0):", True),
    "redistribution_hours": ("Час перерозподілу запитання без відповіді в годинах (число >= 1):", True),
    "wait_days": ("Термін очікування відповіді в днях (число >= 1):", True),
    "rules_schoolkid": ("Новий текст правил для школярів:", False),
    "rules_student": ("Новий текст правил для студентів:", False),
    "rules_data": ("Новий текст про обробку персональних даних:", False),
}


def _is_admin(user_id: int) -> bool:
    return user_id in config.ADMIN_IDS


def _cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="❌ Скасувати", callback_data="adm_cancel_state")]]
    )


async def _notify_assigned_role(
    bot, user_id: int, role: str, nickname: str | None = None
) -> None:
    notifications = {
        "moderator": (
            "Тебе призначено модератором UniBridge. Тепер тобі надходитимуть запитання і відповіді на перевірку.",
            get_moderator_keyboard(),
        ),
        "schoolkid": (
            f"Твій акаунт ({nickname or 'школяр'}) активовано з роллю «Школяр» ✅",
            get_schoolkid_keyboard(),
        ),
        "student": (
            f"Твій акаунт ({nickname or 'студент'}) активовано з роллю «Студент» ✅ Натисни /start, щоб обрати категорії.",
            get_student_keyboard(),
        ),
    }
    payload = notifications.get(role)
    if not payload:
        return
    try:
        await bot.send_message(user_id, payload[0], reply_markup=payload[1])
    except Exception:
        pass


# =====================================================================
# Menu Entry Handlers (registered before any FSM text handlers)
# =====================================================================

@router.message(F.text == "Статистика", StateFilter("*"))
async def admin_stats(message: Message, state: FSMContext) -> None:
    await state.clear()
    if not _is_admin(message.from_user.id):
        await message.answer("Доступ заборонено.")
        return

    stats = await get_statistics()
    await message.answer(
        f"📊 Статистика UniBridge\n"
        f"Школярів: {stats['schoolkids']}\n"
        f"Студентів: {stats['students']}\n"
        f"Отримано запитань: {stats['total_q']}\n"
        f"Схвалено: {stats['approved_q']}\n"
        f"Відхилено: {stats['rejected_q']}\n"
        f"Надіслано відповідей: {stats['sent_ans']}\n"
        f"Без відповіді: {stats['no_ans']}"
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


@router.callback_query(F.data == "adm_cancel_state")
async def admin_cancel_state(callback: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    await state.clear()
    await callback.message.edit_text("Дію скасовано ✅")
    await callback.answer()


# =====================================================================
# Users & Account Registration
# =====================================================================

async def _build_users_page(page: int = 0) -> tuple[str, InlineKeyboardMarkup]:
    page_size = 10
    offset = page * page_size
    rows, total = await list_users_paginated(limit=page_size, offset=offset)
    pending = await get_pending_accounts()

    buttons = [[InlineKeyboardButton(text="➕ Зареєструвати акаунт", callback_data="adm_reg_account")]]
    if pending:
        buttons.append(
            [InlineKeyboardButton(text=f"⏳ Очікують входу ({len(pending)})", callback_data="adm_pending_list")]
        )

    for row in rows:
        label_name = (
            row["nickname"]
            or row["student_name"]
            or row["full_name"]
            or (f"@{row['username']}" if row["username"] else str(row["user_id"]))
        )
        role_label = row["role"] or "без ролі"
        ban_mark = " 🚫" if row["is_blocked"] else ""
        buttons.append(
            [
                InlineKeyboardButton(
                    text=f"{label_name} [{role_label}]{ban_mark}",
                    callback_data=f"adm_user_{row['user_id']}",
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
    await delete_pending_account(int(callback.data.split("_")[3]))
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


@router.callback_query(F.data.startswith("adm_reg_role_"))
async def admin_register_account_role(callback: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return

    chosen_role = callback.data.removeprefix("adm_reg_role_")
    if chosen_role not in ("schoolkid", "student", "moderator"):
        await callback.answer("Некоректна роль.", show_alert=True)
        return

    raw = (await state.get_data()).get("reg_identifier", "").strip()
    if not raw:
        await state.clear()
        await callback.answer("Сесія реєстрації застаріла. Спробуй ще раз.", show_alert=True)
        return

    existing = await find_user_by_identifier(raw)
    await state.clear()

    if existing:
        uid = existing["user_id"]
        if uid in config.ADMIN_IDS:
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
        if uid in config.ADMIN_IDS:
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
    role = "admin" if uid in config.ADMIN_IDS else (user["role"] or "не обрано")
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
    if uid not in config.ADMIN_IDS:
        block_btn = "🔓 Розблокувати" if blocked else "🔒 Заблокувати"
        rows.append([InlineKeyboardButton(text="🔄 Змінити роль", callback_data=f"adm_set_role_{uid}")])
        rows.append([InlineKeyboardButton(text=block_btn, callback_data=f"adm_toggle_block_{uid}")])
        rows.append([InlineKeyboardButton(text="🗑 Видалити дані", callback_data=f"adm_del_user_{uid}")])
    rows.append([InlineKeyboardButton(text="⬅️ До списку", callback_data="adm_users_page_0")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data.startswith("adm_user_"))
async def admin_user_detail(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    user = await get_user(int(callback.data.split("_")[2]))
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
    if uid in config.ADMIN_IDS:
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
    if uid in config.ADMIN_IDS:
        await callback.answer("Адміністратора не можна заблокувати.", show_alert=True)
        return
    user = await get_user(uid)
    if not user:
        await callback.answer("Користувача не знайдено.", show_alert=True)
        return

    await set_user_blocked(uid, not bool(user["is_blocked"]))
    text, kb = _format_user_card(await get_user(uid))
    await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer("Статус оновлено.")


@router.callback_query(F.data.startswith("adm_del_user_"))
async def admin_delete_user_confirm(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    uid = int(callback.data.split("_")[3])
    if uid in config.ADMIN_IDS:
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
# Moderator Management
# =====================================================================

async def _build_mods_menu() -> tuple[str, InlineKeyboardMarkup]:
    mods = await list_moderators()
    pending_mods = await get_pending_accounts(role="moderator")

    lines = ["🛡 Керування модераторами\n"]
    if mods:
        lines.append("Поточні модератори:")
        for m in mods:
            tag = f"@{m['username']}" if m["username"] else (m["nickname"] or m["full_name"] or "")
            lines.append(f"• {m['user_id']} ({tag})")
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
    mods = await list_moderators()
    if not mods:
        await callback.answer("Немає активних модераторів.", show_alert=True)
        return

    buttons = []
    for m in mods:
        label = f"@{m['username']}" if m["username"] else (m["nickname"] or m["full_name"] or "")
        buttons.append(
            [
                InlineKeyboardButton(
                    text=f"Зняти: {m['user_id']} ({label})",
                    callback_data=f"adm_mod_rm_{m['user_id']}",
                )
            ]
        )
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
            uid, "Твої права модератора знято. Дякуємо за допомогу проєкту!"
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
    rows = await list_moderation_logs(limit=15)
    if not rows:
        text = "Історія дій модераторів порожня."
    else:
        lines = ["📜 Останні дії модераторів:\n"]
        for r in rows:
            c_part = f" ({r['comment'][:40]})" if r["comment"] else ""
            lines.append(
                f"• {r['created_at'][:16]} | mod {r['moderator_id']}: {r['action']} {r['target_type']} №{r['target_id']}{c_part}"
            )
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
    rows = await list_violation_reports(limit=10)
    if not rows:
        text = "Повідомлень про порушення немає."
    else:
        lines = ["⚠️ Останні повідомлення про порушення:\n"]
        for r in rows:
            lines.append(
                f"• #{r['id']} ({r['created_at'][:16]}) mod {r['reporter_id']} -> {r['target_type']} №{r['target_id']} (user {r['offender_id']}): {r['reason']}"
            )
        text = "\n".join(lines)

    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад", callback_data="adm_mods_back")]]
    )
    await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer()


# =====================================================================
# Bot Settings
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
# FSM Text Handlers (always registered after menu entry handlers)
# =====================================================================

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
        if target_id in config.ADMIN_IDS:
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
        if target_id in config.ADMIN_IDS:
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
    if data.get("is_int", False):
        if not val.isdigit():
            await message.answer("Потрібно ввести ціле невід’ємне число.", reply_markup=_cancel_kb())
            return
        if key != "question_cooldown_seconds" and int(val) < 1:
            await message.answer("Значення має бути >= 1.", reply_markup=_cancel_kb())
            return

    await set_setting(key, val)
    await state.clear()
    text, kb = await _build_settings_menu()
    await message.answer(f"Налаштування оновлено ✅\n\n{text}", reply_markup=kb)
