from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def get_start_keyboard() -> InlineKeyboardMarkup:
    """Role selection buttons under the welcome message."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🎒 Я школяр", callback_data="role_schoolkid"),
                InlineKeyboardButton(text="🎓 Я студент", callback_data="role_student"),
            ]
        ]
    )


def get_categories_keyboard(
    categories: list[str], selected: str | None = None
) -> InlineKeyboardMarkup:
    """Question category picker with visual check mark on the chosen item."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"{'✅ ' if selected == cat else ''}{cat}",
                    callback_data=f"cat_{idx}",
                )
            ]
            for idx, cat in enumerate(categories)
        ]
    )


def get_categories_with_done_keyboard(
    categories: list[str], selected: list[str]
) -> InlineKeyboardMarkup:
    """Multi-select student category picker with a Done button."""
    keyboard = [
        [
            InlineKeyboardButton(
                text=f"{'✅ ' if cat in selected else ''}{cat}",
                callback_data=f"st_cat_{idx}",
            )
        ]
        for idx, cat in enumerate(categories)
    ]
    keyboard.append([InlineKeyboardButton(text="Готово", callback_data="st_cat_done")])
    return InlineKeyboardMarkup(inline_keyboard=keyboard)


def get_student_question_keyboard(q_id: int) -> InlineKeyboardMarkup:
    """Action buttons attached to a question dispatched to a student."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Відповісти", callback_data=f"answer_q_{q_id}"),
                InlineKeyboardButton(text="Пропустити", callback_data=f"skip_q_{q_id}"),
            ]
        ]
    )


def get_mod_question_keyboard(
    q_id: int, include_clarify: bool = True, include_report: bool = True
) -> InlineKeyboardMarkup:
    """Moderation controls for a pending question."""
    rows = [
        [
            InlineKeyboardButton(text="Схвалити", callback_data=f"mod_q_app_{q_id}"),
            InlineKeyboardButton(text="Відхилити", callback_data=f"mod_q_rej_{q_id}"),
        ]
    ]
    extra = []
    if include_clarify:
        extra.append(
            InlineKeyboardButton(text="Попросити уточнити", callback_data=f"mod_q_cl_{q_id}")
        )
    if include_report:
        extra.append(
            InlineKeyboardButton(text="⚠️ Порушення", callback_data=f"mod_rep_q_{q_id}")
        )
    if extra:
        rows.append(extra)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def get_mod_answer_keyboard(
    ans_id: int, include_clarify: bool = True, include_report: bool = True
) -> InlineKeyboardMarkup:
    """Moderation controls for a pending answer."""
    rows = [
        [
            InlineKeyboardButton(text="Схвалити", callback_data=f"mod_ans_app_{ans_id}"),
            InlineKeyboardButton(text="Відхилити", callback_data=f"mod_ans_rej_{ans_id}"),
        ]
    ]
    extra = []
    if include_clarify:
        extra.append(
            InlineKeyboardButton(text="Попросити уточнити", callback_data=f"mod_ans_cl_{ans_id}")
        )
    if include_report:
        extra.append(
            InlineKeyboardButton(text="⚠️ Порушення", callback_data=f"mod_rep_ans_{ans_id}")
        )
    if extra:
        rows.append(extra)
    return InlineKeyboardMarkup(inline_keyboard=rows)
