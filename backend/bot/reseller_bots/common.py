"""Small pieces the member and owner routers share."""

from __future__ import annotations

import html
import logging

from aiogram.types import Message

from backend.bot import db, reseller, texts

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
        self.sales: set[int] = set()  # new-panel sale ids being approved or rejected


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
    if exc.code == "insufficient" and exc.missing_bytes is not None:
        # The amount is what the owner needs to hear, not the code.
        return texts.RS_INSUFFICIENT.format(gb=exc.missing_bytes / reseller.GB)
    detail = f"{texts.RS_ERROR_FA.get(exc.code, '')} ({esc(exc.message)})"
    return texts.RS_FAILED.format(error=detail)


def discount_lines(q) -> str:
    """The «what you got off» lines under a quote (`topups.Quote`): the code's,
    then the occasion's."""
    lines = ""
    if q.code:
        lines += texts.RB_DISCOUNT_LINE.format(code=esc(q.code), percent=q.percent, list_amount=q.list_amount)
    if q.occasion_percent:
        lines += texts.RB_OCCASION_LINE.format(percent=q.occasion_percent)
    return lines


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


def buyer_label(telegram_id: int, full_name: str | None = None, username: str | None = None) -> str:
    """Who a purchase came from, ready for HTML: their name and @username when
    known (what they just sent, else what the panel remembers), else just a link
    to the account."""
    if not (full_name and username):
        try:
            known = db.get_user(int(telegram_id)) or {}
        except Exception:
            known = {}
        full_name = full_name or known.get("full_name")
        username = username or known.get("username")
    parts = [esc(full_name)] if full_name else []
    if username:
        parts.append("@" + esc(username))
    return " ".join(parts) or f'<a href="tg://user?id={int(telegram_id)}">{int(telegram_id)}</a>'


def sale_caption(sale: dict, buyer: str | None = None) -> str:
    return texts.RB_SALE_CAPTION.format(
        id=sale["id"], buyer=buyer or buyer_label(sale["telegram_id"]), telegram_id=sale["telegram_id"],
        username=esc(sale["username"]), gb=sale["gb"], amount=sale["amount"],
        code_line=texts.RB_RECEIPT_CODE_LINE.format(code=esc(sale["code"])) if sale.get("code") else "",
        occasion_line=(
            texts.RB_SALE_OCCASION_LINE.format(percent=sale["occasion_percent"])
            if sale.get("occasion_percent") else ""
        ),
    )


async def send_sale_receipt(bot, chat_id: int, sale: dict, buyer: str | None = None) -> bool:
    """A purchase's receipt with its approve/reject buttons, to the reseller. A
    photo the bot can no longer resend goes as text."""
    from backend.bot.reseller_bots import keyboards

    markup = keyboards.sale_review_kb(sale["id"])
    caption = sale_caption(sale, buyer)
    try:
        if sale.get("file_id"):
            try:
                await bot.send_photo(chat_id, sale["file_id"], caption=caption, reply_markup=markup)
                return True
            except Exception as exc:
                logger.warning("sale #%s photo could not be sent: %s", sale["id"], exc)
        await bot.send_message(chat_id, caption + texts.RB_RECEIPT_NO_PHOTO, reply_markup=markup)
        return True
    except Exception as exc:
        logger.error("sale #%s could not be delivered to %s: %s", sale["id"], chat_id, exc)
        return False


def sale_error_text(code: str, message: str) -> str:
    """Why a purchase could not be made, for the reseller: Persian for the kind,
    the technical detail in brackets."""
    kind = texts.RB_SALE_ERRORS.get(code) or texts.RS_ERROR_FA.get(code) or ""
    return f"{kind} ({esc(message)})" if kind else esc(message)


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
