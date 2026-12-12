from aiogram.types import KeyboardButton, ReplyKeyboardMarkup


def get_schoolkid_keyboard() -> ReplyKeyboardMarkup:
    """ФВ-2.1: Постійне меню школяра внизу екрана."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Поставити питання")],
            [KeyboardButton(text="Правила")],
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


def get_student_keyboard() -> ReplyKeyboardMarkup:
    """ФВ-3.2: Постійне меню студента внизу екрана."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Мої категорії"), KeyboardButton(text="Правила")],
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


def get_moderator_keyboard() -> ReplyKeyboardMarkup:
    """ФВ-5.1, ФВ-5.3: Інтерфейс модератора."""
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
    """ФВ-6.1, 9.7: Меню адміністратора."""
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
