"""Small pieces the member and owner routers share."""

from __future__ import annotations

import html
import logging

from aiogram.types import Message

from backend.bot import reseller, texts

logger = logging.getLogger(__name__)


class Guard:
    """In-flight markers of ONE reseller bot. aiogram runs every update as its
    own task, so a double-tap can start two handlers before the first one has
    cleared its state; a handler claims its key here first. Per dispatcher, never
    module-level: two reseller bots (and the main bot) share nothing."""

    def __init__(self) -> None:
        self.receipts: set[int] = set()  # telegram ids busy submitting a receipt
        self.reviews: set[int] = set()  # top-up ids being approved or rejected
        self.requests: set[int] = set()  # bot-request ids being approved or rejected


def brand(row: dict) -> str:
    """The reseller's brand name, ready for HTML."""
    return html.escape(str(row.get("brand_name") or row.get("username") or ""))


def esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def price_text(value) -> str:
    """A toman price per GB the way people read it: 3,500 or 1,250.5."""
    number = float(value)
    return f"{number:,.0f}" if number == int(number) else f"{number:,.2f}"


def chunked(parts: list[str], limit: int = 3500) -> list[str]:
    """Join `parts` into messages that each fit Telegram's 4096-character cap."""
    out: list[str] = []
    current = ""
    for part in parts:
        if current and len(current) + len(part) > limit:
            out.append(current)
            current = ""
        current += part
    if current:
        out.append(current)
    return out


def as_int(raw) -> int | None:
    """An id out of callback data; anything else is simply not an id."""
    text = str(raw or "")
    return int(text) if text.isascii() and text.isdigit() and len(text) <= 15 else None


def own_panel(row: dict, telegram_id: int, raw_admin_id) -> dict | None:
    """One of the panels THIS reseller has attached to this Telegram account.
    The id may come from forged callback data; only a panel that really is the
    caller's, under this reseller, is ever returned."""
    admin_id = as_int(raw_admin_id)
    if admin_id is None:
        return None
    return next(
        (m for m in reseller.members_of_telegram(row["admin_id"], telegram_id) if m["admin_id"] == admin_id),
        None,
    )


def own_member(row: dict, raw_admin_id) -> dict | None:
    """A member of THIS reseller by id (owner side): `member_of`, so a member
    of anyone else, a plain sub-admin and an id that does not exist are alike."""
    admin_id = as_int(raw_admin_id)
    return None if admin_id is None else reseller.member_of(row["admin_id"], admin_id)


def failure_text(exc: reseller.ResellerError) -> str:
    detail = f"{texts.RS_ERROR_FA.get(exc.code, '')} ({esc(exc.message)})"
    return texts.RS_FAILED.format(error=detail)


def receipt_caption(topup: dict) -> str:
    code_line = texts.RB_RECEIPT_CODE_LINE.format(code=esc(topup["code"])) if topup.get("code") else ""
    return texts.RB_RECEIPT_CAPTION.format(
        id=topup["id"], username=esc(topup.get("username") or "—"), telegram_id=topup["telegram_id"],
        gb=topup["gb"], amount=topup["amount"], code_line=code_line,
    )


async def send_receipt(bot, chat_id: int, topup: dict) -> bool:
    """The receipt with its approve/reject buttons, to the reseller. A photo the
    bot can no longer resend (the token changed since) goes as text."""
    from backend.bot.reseller_bots import keyboards

    markup = keyboards.receipt_review_kb(topup["id"])
    try:
        if topup.get("file_id"):
            try:
                await bot.send_photo(chat_id, topup["file_id"], caption=receipt_caption(topup), reply_markup=markup)
                return True
            except Exception as exc:
                logger.warning("receipt #%s photo could not be sent: %s", topup["id"], exc)
        await bot.send_message(chat_id, receipt_caption(topup) + texts.RB_RECEIPT_NO_PHOTO, reply_markup=markup)
        return True
    except Exception as exc:
        logger.error("receipt #%s could not be delivered to %s: %s", topup["id"], chat_id, exc)
        return False


async def edit_quietly(message: Message | None, text: str, **kwargs) -> None:
    if message is None:
        return
    try:
        await message.edit_text(text, **kwargs)
    except Exception:
        pass


async def drop_markup(message: Message | None) -> None:
    """Take the buttons off a handled review message (also on a photo)."""
    if message is None:
        return
    try:
        await message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass


async def delete_quietly(message: Message) -> None:
    try:
        await message.delete()
    except Exception:
        pass
