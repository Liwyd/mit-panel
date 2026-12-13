"""Who is talking to a reseller's bot, decided on every update.

The reseller row is read fresh each time, never kept: revoking a reseller or
switching their bot off silences it on the very next message, and a member who
was detached stops being one at once. Roles:

* owner    - the reseller's own Telegram account;
* member   - an account that owns a panel attached to THIS reseller;
* outsider - everyone else, including a member of a different reseller. They
             get one short refusal and nothing reaches a handler.
"""

from __future__ import annotations

import html
import time

from aiogram import BaseMiddleware
from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery

from backend.bot import reseller, texts

# An outsider is answered at most this often, so a stranger who floods the bot
# cannot spend its Telegram send budget on refusals.
REFUSAL_INTERVAL = 30.0
_REFUSAL_MEMORY = 2000


def role_of(row: dict, telegram_id: int) -> str | None:
    owner_id = row.get("telegram_id")
    if owner_id and int(owner_id) == int(telegram_id):
        return "owner"
    if reseller.members_of_telegram(row["admin_id"], telegram_id):
        return "member"
    return None


class ResellerContext(BaseMiddleware):
    """Built once per dispatcher, for one reseller. Puts `reseller` (the fresh
    row) and `role` into the handler data."""

    def __init__(self, reseller_id: int):
        self.reseller_id = reseller_id
        self._refused: dict[int, float] = {}

    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")
        if user is None or getattr(user, "is_bot", False):
            return None
        chat = getattr(event, "chat", None) or getattr(getattr(event, "message", None), "chat", None)
        if chat is not None and chat.type != "private":
            return None  # a group the bot was dropped into: not a conversation it has

        row = reseller.get_active(self.reseller_id)
        if row is None or not row.get("bot_enabled"):
            return None  # revoked or switched off; the runtime is about to stop this bot
        role = role_of(row, user.id)
        if role is None:
            await self._refuse(event, row, user.id)
            return None
        data["reseller"] = row
        data["role"] = role
        return await handler(event, data)

    async def _refuse(self, event, row: dict, user_id: int) -> None:
        now = time.monotonic()
        if now - self._refused.get(user_id, -REFUSAL_INTERVAL) < REFUSAL_INTERVAL:
            if isinstance(event, CallbackQuery):
                await _quiet(event.answer())
            return
        if len(self._refused) >= _REFUSAL_MEMORY:
            self._refused.clear()
        self._refused[user_id] = now
        brand = row.get("brand_name") or row.get("username") or ""
        if isinstance(event, CallbackQuery):
            await _quiet(event.answer(texts.RB_OUTSIDER.format(brand=brand), show_alert=True))
        elif getattr(event, "answer", None) is not None:
            await _quiet(event.answer(texts.RB_OUTSIDER.format(brand=html.escape(brand))))


async def _quiet(awaitable) -> None:
    try:
        await awaitable
    except Exception:
        pass


class HasRole(BaseFilter):
    """Passes only when the middleware decided the sender has this role."""

    def __init__(self, role: str):
        self.role = role

    async def __call__(self, event, role: str | None = None) -> bool:
        return role == self.role
