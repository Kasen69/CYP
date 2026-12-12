from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from config import ADMIN_IDS
from database import get_or_create_user

BLOCKED_TEXT = (
    "Твій доступ до бота обмежено через порушення правил. "
    "Якщо вважаєш це помилкою, звернися до адміністрації проєкту."
)


class BlockedUserMiddleware(BaseMiddleware):
    """Block access for banned users across all message and callback handlers (Додаток А 9.5)."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        user = getattr(event, "from_user", None)
        if not user:
            return await handler(event, data)

        # Admins from config can never be locked out
        if user.id in ADMIN_IDS:
            await get_or_create_user(user.id, user.username, user.full_name)
            return await handler(event, data)

        _, is_blocked = await get_or_create_user(user.id, user.username, user.full_name)
        if is_blocked:
            if isinstance(event, Message):
                await event.answer(BLOCKED_TEXT)
            elif isinstance(event, CallbackQuery):
                await event.answer(BLOCKED_TEXT, show_alert=True)
            return None

        return await handler(event, data)
