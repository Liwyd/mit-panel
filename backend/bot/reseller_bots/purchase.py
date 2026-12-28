"""Buying a NEW panel in a reseller's bot: size, discount code, login, password,
the quote with the card, then the receipt.

For a guest (a stranger) and for a member who wants one more panel. The panel,
once the reseller approves, is created as the reseller's member (see
`sales.approve`). It sits after the role routers in the dispatcher, so their
/start, Cancel and menu handlers win over its free-text steps; they leave a
photo to it while a purchase awaits its receipt (`Buy.receipt`), so a buyer is
not told "no purchase is open".

`build` returns a brand-new Router every call; nothing here is module-level
state. Every handler sits behind `HasRole("guest", "member")`.
"""

from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from backend.bot import panel_client, texts, validation
from backend.bot.card_payment import send_card_instructions
from backend.bot.reseller_bots import keyboards, sales, topups
from backend.bot.reseller_bots.common import (
    Guard, brand, buyer_label, delete_quietly, discount_lines, esc, price_text, send_sale_receipt,
)
from backend.bot.reseller_bots.keyboards import MENU_TEXTS
from backend.bot.reseller_bots.middleware import HasRole, financially_locked
from backend.bot.reseller_bots.states import Buy

logger = logging.getLogger(__name__)


def build(guard: Guard) -> Router:
    router = Router(name="rb_purchase")
    router.message.filter(HasRole("guest", "member"))
    router.callback_query.filter(HasRole("guest", "member"))

    async def not_ready(message: Message, row: dict, state: FSMContext, role: str) -> bool:
        """The reseller has no card, no price or nobody to approve yet: say so, stop."""
        if topups.readiness(row) is None:
            return False
        await state.clear()
        await message.answer(texts.RB_BUY_NOT_READY.format(brand=brand(row)), reply_markup=keyboards.menu_for(role))
        return True

    # ---------------------------------------------------------------- 1. how many GB

    @router.message(F.text == texts.BTN_RB_BUY)
    async def buy_start(message: Message, state: FSMContext, reseller: dict, role: str) -> None:
        await state.clear()
        if financially_locked(reseller):
            await message.answer(texts.RB_FINANCIAL_LOCKED, reply_markup=keyboards.menu_for(role))
            return
        if await not_ready(message, reseller, state, role):
            return
        low, high = topups.limits(reseller)
        await state.set_state(Buy.gb)
        await message.answer(
            texts.RB_BUY_ASK_GB.format(min_gb=low, max_gb=high, price=price_text(reseller["price_per_gb"])),
            reply_markup=keyboards.cancel_kb(),
        )

    @router.message(Buy.gb, F.text, ~F.text.in_(MENU_TEXTS))
    async def got_gb(message: Message, state: FSMContext, reseller: dict, role: str) -> None:
        if await not_ready(message, reseller, state, role):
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
        await state.set_state(Buy.code)
        await message.answer(texts.RB_ASK_CODE, reply_markup=keyboards.buy_code_kb())

    # ---------------------------------------------------------------- 2. discount code (optional)

    async def ask_username(message: Message, state: FSMContext, code: str | None) -> None:
        await state.update_data(code=code)
        await state.set_state(Buy.username)
        await message.answer(texts.SHOP_ASK_USERNAME, reply_markup=keyboards.cancel_kb())

    @router.callback_query(Buy.code, F.data == "rbg_nc")
    async def skip_code(call: CallbackQuery, state: FSMContext) -> None:
        await call.answer()
        if isinstance(call.message, Message):
            await ask_username(call.message, state, None)

    @router.message(Buy.code, F.text == texts.BTN_RB_NO_CODE)
    async def skip_code_typed(message: Message, state: FSMContext) -> None:
        await ask_username(message, state, None)

    @router.message(Buy.code, F.text, ~F.text.in_(MENU_TEXTS))
    async def got_code(message: Message, state: FSMContext, reseller: dict) -> None:
        found = topups.find_code(reseller["admin_id"], message.text)
        if found is None:
            await message.answer(texts.RB_CODE_INVALID, reply_markup=keyboards.buy_code_kb())
            return
        await ask_username(message, state, found["code"])

    # ---------------------------------------------------------------- 3. the login

    @router.message(Buy.username, F.text, ~F.text.in_(MENU_TEXTS))
    async def got_username(message: Message, state: FSMContext) -> None:
        username = message.text.strip().lower()
        if not username:
            await message.answer(texts.SHOP_ASK_USERNAME)
            return
        if not validation.is_valid_username(username):
            await message.answer(texts.USERNAME_INVALID, reply_markup=keyboards.cancel_kb())
            return
        # The main shop's check: MIT Panel's own table and every Marzban panel.
        # If it cannot be asked, call the name free; creating the panel at
        # approval fails safely when it is not.
        try:
            taken = await panel_client.check_username_taken(username)
        except Exception:
            taken = False
        if taken:
            await message.answer(texts.SHOP_USERNAME_TAKEN)
            return
        await state.update_data(username=username)
        await state.set_state(Buy.password)
        await message.answer(texts.SHOP_ASK_PASSWORD, reply_markup=keyboards.cancel_kb())

    # ---------------------------------------------------------------- 4. the password

    @router.message(Buy.password, F.text, ~F.text.in_(MENU_TEXTS))
    async def got_password(message: Message, state: FSMContext, reseller: dict, role: str) -> None:
        password = message.text.strip()
        await delete_quietly(message)  # a password does not belong in the chat history
        if not validation.is_strong_password(password):
            await message.answer(texts.SHOP_PASSWORD_WEAK)
            return
        await state.update_data(password=password)
        await quote_and_pay(message, state, reseller, role)

    # ---------------------------------------------------------------- 5. the quote and the card

    async def quote_and_pay(message: Message, state: FSMContext, row: dict, role: str) -> None:
        if await not_ready(message, row, state, role):
            return
        if financially_locked(row):
            await state.clear()
            await message.answer(texts.RB_FINANCIAL_LOCKED, reply_markup=keyboards.menu_for(role))
            return
        data = await state.get_data()
        if data.get("gb") is None or not data.get("username") or not data.get("password"):
            await state.clear()
            await message.answer(texts.RB_BUY_GONE, reply_markup=keyboards.menu_for(role))
            return
        # The code is looked up again: it may have been switched off since it was typed.
        code = topups.find_code(row["admin_id"], data["code"]) if data.get("code") else None
        q = topups.quote(row, data["gb"], code, topups.occasion_for(row))
        await state.update_data(amount=q.amount, code=q.code, occasion=q.occasion_percent)
        await state.set_state(Buy.receipt)
        holder = row.get("card_holder")
        await send_card_instructions(
            message,
            texts.RB_BUY_CARD_INSTRUCTIONS.format(
                username=esc(data["username"]), gb=q.gb, price=q.amount, card_number=esc(row["card_number"]),
                holder_line=texts.RB_HOLDER_LINE.format(holder=esc(holder)) if holder else "",
                discount_line=discount_lines(q),
            ),
            row["card_number"],
        )

    # ---------------------------------------------------------------- 6. the receipt

    @router.message(Buy.receipt, F.photo)
    async def got_receipt(message: Message, state: FSMContext, bot: Bot, reseller: dict, role: str) -> None:
        user = message.from_user
        if user.id in guard.receipts:
            return  # the same receipt arriving twice: the first one is being filed
        guard.receipts.add(user.id)
        try:
            data = await state.get_data()
            if any(data.get(key) is None for key in ("gb", "amount", "username", "password")):
                await state.clear()
                await message.answer(texts.RB_BUY_GONE, reply_markup=keyboards.menu_for(role))
                return
            q = topups.Quote(
                gb=float(data["gb"]), list_amount=0, percent=0, amount=int(data["amount"]),
                code=data.get("code"), occasion_percent=int(data.get("occasion") or 0),
            )
            try:
                sale_id = sales.create(
                    reseller, user.id, data["username"], data["password"], q, message.photo[-1].file_id
                )
            except sales.SaleError:
                await state.clear()
                await message.answer(
                    texts.RB_BUY_TOO_MANY.format(limit=sales.MAX_PENDING_PER_BUYER),
                    reply_markup=keyboards.menu_for(role),
                )
                return
            await state.clear()  # the password leaves the bot's memory here
            await message.answer(
                texts.RB_BUY_SUBMITTED.format(brand=brand(reseller)), reply_markup=keyboards.menu_for(role)
            )
            sale = sales.get(reseller["admin_id"], sale_id)
            if reseller.get("telegram_id") and sale is not None:
                await send_sale_receipt(
                    bot, int(reseller["telegram_id"]), sale,
                    buyer=buyer_label(user.id, user.full_name, user.username),
                )
        finally:
            guard.receipts.discard(user.id)

    @router.message(Buy.receipt, ~F.text.in_(MENU_TEXTS))
    async def receipt_not_a_photo(message: Message) -> None:
        await message.answer(texts.RB_NOT_A_PHOTO)

    return router
