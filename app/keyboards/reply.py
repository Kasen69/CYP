from __future__ import annotations

from aiogram.types import KeyboardButton, ReplyKeyboardMarkup


def get_schoolkid_keyboard() -> ReplyKeyboardMarkup:
    """Persistent bottom menu for schoolkids."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Поставити питання")],
            [KeyboardButton(text="Правила")],
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


def get_student_keyboard() -> ReplyKeyboardMarkup:
    """Persistent bottom menu for students."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Мої категорії"), KeyboardButton(text="Правила")],
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


def get_moderator_keyboard() -> ReplyKeyboardMarkup:
    """Persistent bottom menu for moderators."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text="Запитання на перевірку"),
                KeyboardButton(text="Відповіді на перевірку"),
            ],
            [KeyboardButton(text="Статуси запитань")],
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


def get_admin_keyboard() -> ReplyKeyboardMarkup:
    """Persistent bottom menu for administrators."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text="Запитання на перевірку"),
                KeyboardButton(text="Відповіді на перевірку"),
            ],
            [
                KeyboardButton(text="Користувачі"),
                KeyboardButton(text="Статистика"),
            ],
            [
                KeyboardButton(text="Керування модераторами"),
                KeyboardButton(text="Налаштування"),
            ],
            [KeyboardButton(text="Правила")],
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


def keyboard_for_role(role: str | None) -> ReplyKeyboardMarkup | None:
    """Return the persistent reply keyboard matching a given user role."""
    mapping = {
        "admin": get_admin_keyboard,
        "moderator": get_moderator_keyboard,
        "schoolkid": get_schoolkid_keyboard,
        "student": get_student_keyboard,
    }
    factory = mapping.get(role or "")
    return factory() if factory else None
