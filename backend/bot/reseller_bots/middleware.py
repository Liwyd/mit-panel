"""Who is talking to a reseller's bot, decided on every update.

The reseller row is read fresh each time, never kept: revoking a reseller or
switching their bot off silences it on the very next message, and a member who
was detached stops being one at once. Roles:

* owner  - the reseller's own Telegram account;
* member - an account that owns a panel attached to THIS reseller;
* guest  - everyone else, including a member of a different reseller. A guest
           may buy a new panel (which then belongs to THIS reseller) and reach
           support; nothing else. Only the guest and purchase routers answer
           them (every other router sits behind `HasRole`), and what those do
           not recognise ends in the factory's fallback, which shows the guest
           menu.
"""

from __future__ import annotations

from aiogram import BaseMiddleware
from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery

from backend.bot import access_lock, db, reseller, texts


def role_of(row: dict, telegram_id: int) -> str:
    owner_id = row.get("telegram_id")
    if owner_id and int(owner_id) == int(telegram_id):
        return "owner"
    if reseller.members_of_telegram(row["admin_id"], telegram_id):
        return "member"
    return "guest"


def financially_locked(row: dict) -> bool:
    lock = db.get_admin_lock(row["username"])
    return lock is not None and not access_lock.is_reseller_lock(lock)


class ResellerContext(BaseMiddleware):
    """Built once per dispatcher, for one reseller. Puts `reseller` (the fresh
    row) and `role` into the handler data."""

    def __init__(self, reseller_id: int):
        self.reseller_id = reseller_id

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
        data["reseller"] = row
        data["role"] = role_of(row, user.id)
        if data["role"] == "owner" and financially_locked(row):
            # Keep support and receipt uploads available for existing buyers.
            if isinstance(event, CallbackQuery):
                await event.answer(texts.RB_FINANCIAL_LOCKED, show_alert=True)
            elif hasattr(event, "answer"):
                await event.answer(texts.RB_FINANCIAL_LOCKED)
            return None
        return await handler(event, data)


class HasRole(BaseFilter):
    """Passes only when the middleware decided the sender has one of these roles."""

    def __init__(self, *roles: str):
        self.roles = roles

    async def __call__(self, event, role: str | None = None) -> bool:
        return role in self.roles
