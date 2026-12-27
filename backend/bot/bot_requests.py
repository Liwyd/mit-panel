"""«درخواست ربات فروش»: a request for a mit-seller bot, in two stages.

An ordinary buyer asks the superadmin directly (stage 'superadmin'). A
reseller's member asks their reseller first (stage 'reseller'); only a request
the reseller approves becomes a 'superadmin' one, and then the superadmins are
told exactly as they are for an ordinary request. A request still waiting for
its reseller is invisible to the superadmin's list and cannot be opened by them.

Nothing here is a router: the main bot's handler, the reseller bots and the
web API all call these same functions, so the three entrances cannot drift.
"""

from __future__ import annotations

import html
import logging

from backend.bot import db, main_bot, reseller, texts
from backend.bot.config import bot_config

logger = logging.getLogger(__name__)

STAGE_RESELLER = "reseller"
STAGE_SUPERADMIN = "superadmin"


def display_name(telegram_id: int, username: str | None = None, full_name: str | None = None) -> str:
    """The name the superadmin's notice carries: full name, else @username, else the id."""
    if not full_name or not username:
        try:
            known = db.get_user(telegram_id) or {}
        except Exception:
            known = {}
        full_name = full_name or known.get("full_name")
        username = username or known.get("username")
    return full_name or username or str(telegram_id)


async def notify_superadmins(telegram_id: int, name: str, *, bot=None) -> int:
    """The notice an ordinary request sends. Returns how many superadmins got it."""
    text = texts.BOT_REQUEST_REVIEW.format(name=name, telegram_id=telegram_id)
    delivered = 0
    async with main_bot.borrowed(bot) as active:
        if active is None:
            logger.error("bot request of %s could not be announced: no bot token", telegram_id)
            return 0
        for superadmin_id in bot_config.superadmin_id_list:
            try:
                await active.send_message(superadmin_id, text)
                delivered += 1
            except Exception:
                continue
    return delivered


# ------------------------------------------------------------------ the reseller's side


def pending_for(reseller_id: int) -> list[dict]:
    """The requests waiting for this reseller, oldest first."""
    return db.list_pending_bot_requests(STAGE_RESELLER, reseller_id)


def _own(reseller_id: int, request_id: int) -> dict | None:
    """The request, only if it is this reseller's and still waits for them."""
    req = db.get_bot_request(request_id)
    if (
        req is None
        or req.get("reseller_id") != reseller_id
        or req.get("stage") != STAGE_RESELLER
        or req.get("status") != "pending"
    ):
        return None
    return req


def describe(row: dict, request: dict) -> dict:
    """A waiting request the way the reseller's panel lists it: who asked, and
    which of the reseller's panels they own."""
    telegram_id = int(request["telegram_id"])
    panels = [m["username"] for m in reseller.members_of_telegram(row["admin_id"], telegram_id)]
    return {
        "id": request["id"],
        "telegram_id": telegram_id,
        "telegram_username": request.get("username"),
        "name": display_name(telegram_id, request.get("username")),
        "members": panels,
        "created_at": request.get("created_at"),
    }


async def submit_member_request(
    row: dict, telegram_id: int, username: str | None, full_name: str | None, *, via_bot=None, main=None
) -> int | None:
    """Record a member's request for their reseller and tell the reseller.

    `via_bot` is the reseller's own bot when the member is talking to it (the
    notice goes out through it, with its approve/reject buttons); `main` is the
    main bot when the request came in there. None means one request is already
    open. The superadmins hear nothing at this stage."""
    if db.get_pending_bot_request(telegram_id):
        return None
    request_id = db.create_bot_request(
        telegram_id, username, stage=STAGE_RESELLER, reseller_id=row["admin_id"]
    )
    name = display_name(telegram_id, username, full_name)
    await notify_reseller_of_request(row, request_id, telegram_id, name, via_bot=via_bot, main=main)
    return request_id


async def notify_reseller_of_request(
    row: dict, request_id: int, telegram_id: int, name: str, *, via_bot=None, main=None
) -> None:
    from backend.bot import reseller_runtime
    from backend.bot.reseller_bots import keyboards as rb_keyboards

    owner_id = row.get("telegram_id")
    if not owner_id:
        logger.warning("reseller %s has no Telegram id: request #%s waits in the panel", row["admin_id"], request_id)
        return
    body = texts.RB_BOTREQ_REVIEW.format(name=html.escape(name), telegram_id=telegram_id)
    markup = rb_keyboards.bot_request_kb(request_id)
    try:
        if via_bot is not None:
            await via_bot.send_message(owner_id, body, reply_markup=markup)
            return
    except Exception as exc:
        logger.warning("reseller %s could not be told of request #%s: %s", row["admin_id"], request_id, exc)
        # Try the live runtime and then the main bot without its inline
        # callbacks; the request is already in the queue, so losing this send
        # must not leave the owner unaware.
    await reseller_runtime.notify(
        row["admin_id"], owner_id, body, reply_markup=markup,
        fallback_text=body + texts.RB_BOTREQ_VIA_PANEL, main=main,
    )


async def approve(reseller_id: int, request_id: int, *, main=None, via=None) -> bool:
    """Pass the member's request up: to the reseller above when this one is
    nested, otherwise to the superadmins. True only for the one call that
    moved it, so a double tap (or the panel and the bot at once) tells the next
    party once. `via` is the reseller's bot the decision was made in; the
    requester is told through it."""
    req = _own(reseller_id, request_id)
    if req is None:
        return False
    above = reseller.parent_of(reseller_id)
    if above is not None:
        if not db.promote_bot_request(request_id, reseller_id, above):
            return False
        parent = reseller.get_active(above)
        telegram_id = int(req["telegram_id"])
        name = display_name(telegram_id, req.get("username"))
        if parent is not None:
            await notify_reseller_of_request(parent, request_id, telegram_id, name, main=main)
        await _tell_requester(reseller_id, telegram_id, texts.RB_BOTREQ_ESCALATED, main=main, via=via)
        return True
    if not db.promote_bot_request(request_id, reseller_id):
        return False
    telegram_id = int(req["telegram_id"])
    await notify_superadmins(telegram_id, html.escape(display_name(telegram_id, req.get("username"))), bot=main)
    await _tell_requester(reseller_id, telegram_id, texts.RB_BOTREQ_FORWARDED, main=main, via=via)
    return True


async def reject(reseller_id: int, request_id: int, *, main=None, via=None) -> bool:
    """Close the member's request and tell them."""
    req = _own(reseller_id, request_id)
    if req is None:
        return False
    row = reseller.get(reseller_id) or {}
    if not db.mark_bot_request_reviewed(
        request_id, "rejected", int(row.get("telegram_id") or 0),
        stage=STAGE_RESELLER, reseller_id=reseller_id,
    ):
        return False
    await _tell_requester(reseller_id, int(req["telegram_id"]), texts.RB_BOTREQ_REJECTED, main=main, via=via)
    return True


async def _tell_requester(
    reseller_id: int, telegram_id: int, text: str, *, main=None, via=None
) -> None:
    from backend.bot import reseller_runtime

    if via is not None:
        try:
            await via.send_message(telegram_id, text)
            return
        except Exception as exc:
            logger.warning("requester %s could not be told through the reseller bot: %s", telegram_id, exc)
    await reseller_runtime.notify(reseller_id, telegram_id, text, main=main)
