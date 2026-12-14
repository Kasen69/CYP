from __future__ import annotations

from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from app import config
from app.database import get_or_create_user
from app.texts import BLOCKED_TEXT


class BlockedUserMiddleware(BaseMiddleware):
    """Prevent blocked users from interacting with any message or callback handler."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        user = getattr(event, "from_user", None)
        if not user:
            return await handler(event, data)

        if user.id in config.ADMIN_IDS:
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
