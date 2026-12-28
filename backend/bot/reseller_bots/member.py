"""A reseller bot's member side: their panels, card top-up, password, a mit-seller
bot request and support.

`build` returns a brand-new Router every call; nothing here is module-level
state. Every handler sits behind `HasRole("member")`, and every id that comes
back in callback data is re-resolved to a panel the caller really owns under
THIS reseller (`own_panel`) before it is used.
"""

from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.filters import CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from backend.bot import bot_requests, db, panel_client, panels, texts, validation
from backend.bot import reseller as rs
from backend.bot.card_payment import send_card_instructions
from backend.bot.panel_client import PanelClientError
from backend.bot.reseller_bots import delivery, keyboards, topups
from backend.bot.reseller_bots.common import (
    Guard, brand, chunked, delete_quietly, discount_lines, esc, own_panel, price_text, send_receipt,
)
from backend.bot.reseller_bots.keyboards import MENU_TEXTS
from backend.bot.reseller_bots.middleware import HasRole, financially_locked
from backend.bot.reseller_bots.states import Buy, Password, TopUp
from backend.bot.units import bytes_to_gb

logger = logging.getLogger(__name__)


def panel_line(member: dict) -> str:
    """One panel for «📊 پنل‌های من»: name, server, what is left, expiry, state."""
    if member.get("locked"):
        status = texts.RB_STATUS_LOCKED
    elif not member.get("is_active"):
        status = texts.RB_STATUS_DISABLED
    else:
        status = texts.RB_STATUS_ACTIVE
    return texts.RB_PANEL_LINE.format(
        username=esc(member["username"]),
        panel=esc(member.get("panel") or "—"),
        remaining_gb=bytes_to_gb(member.get("traffic")),
        initial_gb=bytes_to_gb(member.get("initial_traffic")),
        expiry=panels.format_expiry(member.get("expiry_date")),
        status=status,
    )


def support_contact(row: dict) -> str | None:
    """How a member reaches the reseller: their @username when the panel has
    seen it, else a mention link by id."""
    owner_id = row.get("telegram_id")
    if not owner_id:
        return None
    try:
        known = db.get_user(int(owner_id)) or {}
    except Exception:
        known = {}
    if known.get("username"):
        return "@" + esc(known["username"])
    return f'<a href="tg://user?id={int(owner_id)}">{brand(row)}</a>'


def build(guard: Guard) -> Router:
    router = Router(name="rb_member")
    router.message.filter(HasRole("member"))
    router.callback_query.filter(HasRole("member"))

    def menu():
        return keyboards.member_menu_kb()

    # ---------------------------------------------------------------- basics

    @router.message(CommandStart())
    async def start(message: Message, state: FSMContext, bot: Bot, reseller: dict) -> None:
        await state.clear()
        await message.answer(
            texts.RB_WELCOME_MEMBER.format(name=esc(message.from_user.full_name), brand=brand(reseller)),
            reply_markup=menu(),
        )
        await delivery.notify_first_start(bot, reseller, message.from_user)  # never raises

    @router.message(F.text == texts.BTN_CANCEL)
    async def cancel(message: Message, state: FSMContext) -> None:
        await state.clear()
        await message.answer(texts.RB_CANCELLED, reply_markup=menu())

    @router.message(F.text == texts.BTN_RB_MY_PANELS)
    async def my_panels(message: Message, state: FSMContext, reseller: dict) -> None:
        await state.clear()
        mine = reseller_panels(reseller, message.from_user.id)
        if not mine:
            await message.answer(texts.RB_NO_PANELS, reply_markup=menu())
            return
        pages = chunked([texts.RB_PANELS_HEADER] + [panel_line(m) for m in mine])
        # Like the main bot's list: the reseller's login buttons right under it.
        # Without any, the menu goes there as before.
        under = keyboards.reseller_login_kb(reseller.get("slug")) or menu()
        for index, page in enumerate(pages):
            await message.answer(page, reply_markup=under if index == len(pages) - 1 else None)

    @router.message(F.text == texts.BTN_RB_SUPPORT)
    async def support(message: Message, state: FSMContext, reseller: dict) -> None:
        await state.clear()
        contact = support_contact(reseller)
        if contact is None:
            await message.answer(texts.RB_SUPPORT_NONE.format(brand=brand(reseller)), reply_markup=menu())
            return
        await message.answer(
            texts.RB_SUPPORT_TEXT.format(brand=brand(reseller), contact=contact, user_id=message.from_user.id),
            reply_markup=menu(),
        )

    def reseller_panels(row: dict, telegram_id: int) -> list[dict]:
        return rs.members_of_telegram(row["admin_id"], telegram_id)

    # ---------------------------------------------------------------- picking a panel

    async def choose_panel(message: Message, state: FSMContext, row: dict, action: str, begin) -> None:
        """The one panel when there is just one, else a picker; `begin` takes it from there."""
        mine = reseller_panels(row, message.from_user.id)
        if not mine:
            await message.answer(texts.RB_NO_PANELS, reply_markup=menu())
        elif len(mine) == 1:
            await begin(message, state, row, mine[0])
        else:
            await message.answer(texts.RB_CHOOSE_PANEL, reply_markup=keyboards.panel_picker_kb(mine, action))

    @router.callback_query(F.data.startswith("rbp:"))
    async def picked_panel(call: CallbackQuery, state: FSMContext, reseller: dict) -> None:
        _, _, raw = call.data.partition(":")
        action, _, admin_id = raw.partition(":")
        member = own_panel(reseller, call.from_user.id, admin_id)
        if member is None or action not in ("topup", "pwd") or not isinstance(call.message, Message):
            await call.answer(texts.RB_PANEL_GONE, show_alert=True)
            return
        await call.answer()
        await (begin_topup if action == "topup" else begin_password)(call.message, state, reseller, member)

    # ---------------------------------------------------------------- «💳 شارژ حجم»

    async def not_ready(message: Message, row: dict, state: FSMContext) -> bool:
        reason = topups.readiness(row)
        if reason is None:
            return False
        await state.clear()
        await message.answer(texts.RB_TOPUP_NOT_READY.format(brand=brand(row)), reply_markup=menu())
        return True

    @router.message(F.text == texts.BTN_RB_TOPUP)
    async def topup_start(message: Message, state: FSMContext, reseller: dict) -> None:
        await state.clear()
        if financially_locked(reseller):
            await message.answer(texts.RB_FINANCIAL_LOCKED, reply_markup=menu())
            return
        if await not_ready(message, reseller, state):
            return
        await choose_panel(message, state, reseller, "topup", begin_topup)

    async def begin_topup(message: Message, state: FSMContext, row: dict, member: dict) -> None:
        if await not_ready(message, row, state):
            return
        low, high = topups.limits(row)
        await state.set_state(TopUp.amount)
        await state.update_data(admin_id=member["admin_id"])
        await message.answer(
            texts.RB_ASK_AMOUNT.format(
                username=esc(member["username"]), min_gb=low, max_gb=high,
                price=price_text(row["price_per_gb"]),
            ),
            reply_markup=keyboards.cancel_kb(),
        )

    @router.message(TopUp.amount, F.text, ~F.text.in_(MENU_TEXTS))
    async def got_amount(message: Message, state: FSMContext, reseller: dict) -> None:
        if await not_ready(message, reseller, state):
            return
        gb = topups.parse_number(message.text)
        if gb is None:
            await message.answer(texts.RB_AMOUNT_INVALID)
            return
        low, high = topups.limits(reseller)
        if gb < low:
            await message.answer(texts.RB_AMOUNT_BELOW.format(min_gb=low))
            return
        if gb > high:
            await message.answer(texts.RB_AMOUNT_ABOVE.format(max_gb=high))
            return
        await state.update_data(gb=gb)
        await state.set_state(TopUp.code)
        await message.answer(texts.RB_ASK_CODE, reply_markup=keyboards.code_step_kb())

    @router.message(TopUp.code, F.text == texts.BTN_RB_NO_CODE)
    async def no_code(message: Message, state: FSMContext, reseller: dict) -> None:
        await quote_and_pay(message, state, reseller, None)

    @router.message(TopUp.code, F.text, ~F.text.in_(MENU_TEXTS))
    async def got_code(message: Message, state: FSMContext, reseller: dict) -> None:
        code = topups.find_code(reseller["admin_id"], message.text)
        if code is None:
            await message.answer(texts.RB_CODE_INVALID)
            return
        await quote_and_pay(message, state, reseller, code)

    async def quote_and_pay(message: Message, state: FSMContext, row: dict, code: dict | None) -> None:
        if await not_ready(message, row, state):
            return
        if financially_locked(row):
            await state.clear()
            await message.answer(texts.RB_FINANCIAL_LOCKED, reply_markup=menu())
            return
        data = await state.get_data()
        if data.get("gb") is None or own_panel(row, message.from_user.id, data.get("admin_id")) is None:
            await state.clear()
            await message.answer(texts.RB_PANEL_GONE, reply_markup=menu())
            return
        q = topups.quote(row, data["gb"], code, topups.occasion_for(row))
        await state.update_data(amount=q.amount, code=q.code, percent=q.percent, occasion=q.occasion_percent)
        await state.set_state(TopUp.receipt)
        holder = row.get("card_holder")
        await send_card_instructions(
            message,
            texts.RB_CARD_INSTRUCTIONS.format(
                gb=q.gb, price=q.amount, discount_line=discount_lines(q), card_number=esc(row["card_number"]),
                holder_line=texts.RB_HOLDER_LINE.format(holder=esc(holder)) if holder else "",
            ),
            row["card_number"],
        )

    @router.message(TopUp.receipt, F.photo)
    async def got_receipt(message: Message, state: FSMContext, bot: Bot, reseller: dict) -> None:
        user_id = message.from_user.id
        if user_id in guard.receipts:
            return  # the same receipt arriving twice: the first one is being filed
        guard.receipts.add(user_id)
        try:
            data = await state.get_data()
            member = own_panel(reseller, user_id, data.get("admin_id"))
            if member is None or data.get("amount") is None or data.get("gb") is None:
                await state.clear()
                await message.answer(texts.RB_PANEL_GONE, reply_markup=menu())
                return
            q = topups.Quote(
                gb=float(data["gb"]), list_amount=0, percent=int(data.get("percent") or 0),
                amount=int(data["amount"]), code=data.get("code"),
                occasion_percent=int(data.get("occasion") or 0),
            )
            try:
                topup_id = topups.create(reseller, member, user_id, q, message.photo[-1].file_id)
            except topups.TopupError:
                await message.answer(texts.RB_TOO_MANY_PENDING.format(limit=topups.MAX_PENDING_PER_PAYER), reply_markup=menu())
                await state.clear()
                return
            await state.clear()
            await message.answer(texts.RB_RECEIPT_SUBMITTED, reply_markup=menu())
            topup = topups.get(reseller["admin_id"], topup_id)
            if reseller.get("telegram_id") and topup is not None:
                await send_receipt(bot, int(reseller["telegram_id"]), topup)
        finally:
            guard.receipts.discard(user_id)

    @router.message(TopUp.receipt, ~F.text.in_(MENU_TEXTS))
    async def receipt_not_a_photo(message: Message) -> None:
        await message.answer(texts.RB_NOT_A_PHOTO)

    # Not while a purchase awaits its receipt: that photo is the purchase router's.
    @router.message(F.photo, ~StateFilter(Buy.receipt))
    async def stray_photo(message: Message) -> None:
        if message.media_group_id:
            return  # the rest of an album whose first photo was already filed
        await message.answer(texts.RB_STRAY_PHOTO, reply_markup=menu())

    # ---------------------------------------------------------------- «🔑 تغییر رمز»

    @router.message(F.text == texts.BTN_RB_PASSWORD)
    async def password_start(message: Message, state: FSMContext, reseller: dict) -> None:
        await state.clear()
        await choose_panel(message, state, reseller, "pwd", begin_password)

    async def begin_password(message: Message, state: FSMContext, row: dict, member: dict) -> None:
        await state.set_state(Password.current)
        await state.update_data(admin_id=member["admin_id"])
        await message.answer(
            texts.RB_ASK_CURRENT_PASSWORD.format(username=esc(member["username"])), reply_markup=keyboards.cancel_kb()
        )

    @router.message(Password.current, F.text, ~F.text.in_(MENU_TEXTS))
    async def got_current_password(message: Message, state: FSMContext) -> None:
        current = message.text.strip()
        await delete_quietly(message)  # a password does not belong in the chat history
        if not current:
            await message.answer(texts.RB_PASSWORD_EMPTY)
            return
        await state.update_data(current=current)
        await state.set_state(Password.new)
        await message.answer(texts.RB_ASK_NEW_PASSWORD, reply_markup=keyboards.cancel_kb())

    @router.message(Password.new, F.text, ~F.text.in_(MENU_TEXTS))
    async def got_new_password(message: Message, state: FSMContext, reseller: dict) -> None:
        new_password = message.text.strip()
        await delete_quietly(message)
        if not validation.is_strong_password(new_password):
            await message.answer(texts.RB_PASSWORD_WEAK)
            return
        data = await state.get_data()
        await state.clear()
        member = own_panel(reseller, message.from_user.id, data.get("admin_id"))
        if member is None or not data.get("current"):
            await message.answer(texts.RB_PANEL_GONE, reply_markup=menu())
            return
        try:
            await panel_client.change_password(
                telegram_id=message.from_user.id,
                current_password=data["current"],
                new_password=new_password,
                username=member["username"],
            )
        except PanelClientError as exc:
            wrong = "Current password is incorrect" in str(exc)
            await message.answer(
                texts.RB_PASSWORD_WRONG if wrong else texts.RB_PASSWORD_FAILED.format(error=esc(exc)),
                reply_markup=menu(),
            )
            return
        except Exception:
            logger.exception("password change failed for %s", member["username"])
            await message.answer(texts.RB_PASSWORD_FAILED.format(error="—"), reply_markup=menu())
            return
        await message.answer(texts.RB_PASSWORD_DONE.format(username=esc(member["username"])), reply_markup=menu())

    # ---------------------------------------------------------------- «🤖 درخواست ربات فروش»

    @router.message(F.text == texts.BTN_RB_REQUEST_BOT)
    async def request_bot(message: Message, state: FSMContext, bot: Bot, reseller: dict) -> None:
        await state.clear()
        user = message.from_user
        request_id = await bot_requests.submit_member_request(
            reseller, user.id, user.username, user.full_name, via_bot=bot
        )
        if request_id is None:
            await message.answer(texts.RB_BOTREQ_PENDING, reply_markup=menu())
            return
        await message.answer(texts.RB_BOTREQ_SENT.format(brand=brand(reseller)), reply_markup=menu())

    return router
