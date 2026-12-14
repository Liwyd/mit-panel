"""What a reseller's bot tells people on its own initiative: the login of a new
panel (to its owner, to the reseller) and the «someone started your bot» notice.

Nothing here raises. Each function reports whether Telegram took the message
(or just logs), so a caller that already did its real work (a panel is made, a
/start is answered) is never undone by a failed notification. The login
addresses go under the text as link buttons (`keyboards.reseller_login_kb`),
never as raw links in it.
"""

from __future__ import annotations

import asyncio
import logging

from aiogram.exceptions import TelegramBadRequest

from backend.bot import reseller, texts
from backend.bot.reseller_bots import keyboards
from backend.bot.reseller_bots.common import buyer_label, esc

logger = logging.getLogger(__name__)

# Fire-and-forget deliveries in flight; held so asyncio cannot drop a task that nothing awaits.
_tasks: set[asyncio.Task] = set()


async def _send(bot, chat_id: int, text: str, markup=None) -> bool:
    try:
        await bot.send_message(chat_id, text, reply_markup=markup)
        return True
    except Exception as exc:
        logger.warning("reseller bot could not message %s: %s", chat_id, exc)
        return False


async def send_login(bot, chat_id: int, text: str, slug: str | None) -> bool:
    """A message that carries a login, with the reseller's login buttons under
    it. Telegram refuses a whole message over a link button it dislikes
    (BUTTON_URL_INVALID); the login is the point, so that is retried once
    without the buttons."""
    markup = keyboards.reseller_login_kb(slug)
    try:
        await bot.send_message(chat_id, text, reply_markup=markup)
        return True
    except TelegramBadRequest as exc:
        if markup is None:
            logger.warning("reseller bot could not message %s: %s", chat_id, exc)
            return False
        logger.warning("login buttons refused for %s (%s); sending the login without them", chat_id, exc)
    except Exception as exc:
        logger.warning("reseller bot could not message %s: %s", chat_id, exc)
        return False
    return await _send(bot, chat_id, text)


# ------------------------------------------------------------------ a new panel's login


async def hand_over_login(
    bot, row: dict, chat_id: int, *, username: str, password: str, gb, menu=None
) -> bool:
    """The login of a new panel to the person who owns it, in the main shop's
    style, with the reseller's login buttons; then a second message whose only
    job is to put the member menu on their keyboard right away (it was the guest
    menu, or none). True when the login itself got through."""
    try:
        text = texts.RB_SALE_APPROVED_BUYER.format(
            username=esc(username), password=esc(password), gb=float(gb or 0)
        )
        if not await send_login(bot, chat_id, text, row.get("slug")):
            return False
        await _send(bot, chat_id, texts.RB_MEMBER_MENU_PROMPT, menu if menu is not None else keyboards.member_menu_kb())
        return True
    except Exception:
        logger.warning("the login of %s could not be handed over", username, exc_info=True)
        return False


async def show_owner_login(
    bot, row: dict, owner_id: int, *, buyer_id: int, username: str, password: str, gb, panel: str | None
) -> bool:
    """The same login to the reseller, with who it is for and which server it
    is on (the main bot's PANEL_LINK_INFO for the superadmin)."""
    try:
        text = texts.RB_SALE_CREDENTIALS_OWNER.format(
            buyer=buyer_label(buyer_id), telegram_id=int(buyer_id), panel=esc(panel or "—"),
            username=esc(username), password=esc(password), gb=float(gb or 0),
        )
        return await send_login(bot, owner_id, text, row.get("slug"))
    except Exception:
        logger.warning("the login of %s could not be shown to the reseller", username, exc_info=True)
        return False


async def deliver_new_member(reseller_id: int, telegram_id: int, *, username: str, password: str, gb) -> bool:
    """A member the reseller made in the web panel for a Telegram account:
    their login, buttons and member menu, through the reseller's own bot (the
    one `reseller_runtime` is polling with; nothing is sent while it is down,
    and the account must have started it, or Telegram refuses). Not for the
    reseller's own account, who just typed that login."""
    try:
        from backend.bot import reseller_runtime

        bot = reseller_runtime.live_bot(reseller_id)
        row = reseller.get_active(reseller_id)
        if bot is None or row is None or not row.get("bot_enabled"):
            return False
        owner_id = row.get("telegram_id")
        if owner_id and int(owner_id) == int(telegram_id):
            return False
        return await hand_over_login(bot, row, int(telegram_id), username=username, password=password, gb=gb)
    except Exception:
        logger.warning("the login of %s could not be sent through the reseller's bot", username, exc_info=True)
        return False


def deliver_new_member_later(reseller_id: int, telegram_id: int, *, username: str, password: str, gb) -> None:
    """`deliver_new_member` in its own task: it can neither fail nor slow the
    creation it follows."""
    try:
        task = asyncio.get_running_loop().create_task(
            deliver_new_member(reseller_id, telegram_id, username=username, password=password, gb=gb)
        )
    except Exception:
        logger.exception("could not schedule the login of %s", username)
        return
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


# ------------------------------------------------------------------ «someone started your bot»


async def notify_first_start(bot, row: dict, user) -> None:
    """Tell the reseller, once per (reseller, Telegram account), that someone
    started their bot: name, @username, id and whether they own a panel here.
    The row is written before anything is sent, so a failed send is not retried
    on the next /start and two /starts at once tell the reseller once."""
    try:
        if not reseller.note_bot_user(row["admin_id"], user.id):
            return
        owner_id = row.get("telegram_id")
        if not owner_id or int(owner_id) == user.id:
            return
        mine = reseller.members_of_telegram(row["admin_id"], user.id)
        status = (
            texts.RB_NEW_START_LINKED.format(panels=esc(", ".join(m["username"] for m in mine)))
            if mine else texts.RB_NEW_START_UNLINKED
        )
        text = texts.RB_NEW_START_NOTICE.format(
            full_name=esc(user.full_name or "—"),
            username=esc(f"@{user.username}" if user.username else "—"),
            telegram_id=user.id, status=status,
        )
        await _send(bot, int(owner_id), text, keyboards.message_user_kb(user.username))
    except Exception:
        logger.warning("the start of %s could not be reported to the reseller", getattr(user, "id", None), exc_info=True)
