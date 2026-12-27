"""Admin-facing top-up flow:
pick panel (skipped if they own one) -> GB amount -> auto-computed invoice
-> پرداخت -> payment method (card receipt / wallet / delayed credit /
consumption credit) -> granted immediately except for card, which needs a
receipt -> submitted for review.
"""

from __future__ import annotations

import html
import math
import os
import uuid

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, Message
from requests import RequestException

from backend.bot import auto_approve, channel_reminder, keyboards, notify, texts
from backend.bot.card_payment import send_card_instructions
from backend.bot.nav import ALL_MENU_TEXTS, menu_kb_for
from backend.bot.panels import choose_panel, owned_panel
from backend.bot.states import TopUp
from backend.bot import consumption, db, metering, reseller
from backend.bot.consumption_ledger import BillingDeferred
from backend.services.marzban.api import MarzbanAPIError
from backend.bot.config import bot_config as settings
from backend.bot import panel_client
from backend.bot.units import bytes_to_gb

router = Router(name="topup")


async def _refuse_nested_topup(message: Message, state: FSMContext, user_id: int, username: str) -> bool:
    """Stop a nested reseller's member from buying volume in the main bot."""
    if not reseller.under_nested_reseller(username):
        return False
    await state.clear()
    await message.answer(texts.RS_ASK_OWN_RESELLER, reply_markup=await menu_kb_for(user_id))
    return True


async def _ask_amount(message: Message, state: FSMContext, username: str) -> None:
    # Check before redirect: a nested reseller cannot run their own bot.
    if await _refuse_nested_topup(message, state, message.chat.id, username):
        return
    # A reseller's member whose reseller runs a top-up bot of their own buys
    # volume there, not here. Everyone else goes on exactly as before.
    reseller_bot = reseller.topup_redirect_bot(username)
    if reseller_bot:
        await state.clear()
        await message.answer(
            texts.RS_USE_RESELLER_BOT.format(bot=html.escape(reseller_bot)),
            reply_markup=await menu_kb_for(message.chat.id),
        )
        return
    if metering.is_metered_username(username):
        # Billed for real usage: buying GB would only be paid for twice.
        await state.clear()
        await message.answer(
            texts.METERED_NO_TOPUP.format(username=html.escape(username)),
            reply_markup=await menu_kb_for(message.chat.id),
        )
        return
    await state.update_data(panel_username=username)
    await state.set_state(TopUp.amount_gb)
    await message.answer(
        texts.ASK_AMOUNT_GB_CHOICE, reply_markup=keyboards.topup_amount_kb()
    )


@router.message(F.text == texts.BTN_TOPUP)
async def start_topup(message: Message, state: FSMContext) -> None:
    admin = await choose_panel(message, "topup")
    if admin:
        await _ask_amount(message, state, admin["username"])


@router.callback_query(F.data.startswith("pick:topup:"))
async def picked_panel_for_topup(call: CallbackQuery, state: FSMContext) -> None:
    username = call.data.split(":", 2)[2]
    target = await owned_panel(call.from_user.id, username)
    if not target:
        await call.answer(texts.NOT_LINKED_RETRY, show_alert=True)
        return
    await call.answer()
    await _ask_amount(call.message, state, username)


@router.callback_query(F.data.startswith("topup_gb:"), TopUp.amount_gb)
async def pick_amount_gb(call: CallbackQuery, state: FSMContext) -> None:
    choice = call.data.split(":", 1)[1]
    await call.answer()
    if choice == "custom":
        await call.message.answer(
            texts.ASK_AMOUNT_GB_CUSTOM, reply_markup=keyboards.cancel_kb()
        )
        return
    await _price_and_invoice(call.message, state, float(choice))


@router.message(TopUp.amount_gb, ~F.text.in_(ALL_MENU_TEXTS))
async def get_amount_gb(message: Message, state: FSMContext) -> None:
    try:
        amount = float((message.text or "").strip().replace(",", "."))
    except ValueError:
        amount = None

    if amount is None or not math.isfinite(amount) or amount <= 0:
        await message.answer(texts.INVALID_AMOUNT_GB)
        return
    # Separate messages for the two bounds: "invalid number" tells someone who
    # typed 100 nothing about what to do next.
    if amount < settings.min_gb:
        await message.answer(texts.BELOW_MIN_GB.format(min_gb=settings.min_gb))
        return
    if amount > settings.max_gb:
        await message.answer(texts.ABOVE_MAX_GB.format(max_gb=settings.max_gb))
        return

    await _price_and_invoice(message, state, amount)


async def _price_and_invoice(message: Message, state: FSMContext, amount: float) -> None:
    data = await state.get_data()
    panel_username = data.get("panel_username", "")
    if await _refuse_nested_topup(message, state, message.chat.id, panel_username):
        return
    if metering.is_metered_username(panel_username):
        await state.clear()
        await message.answer(
            texts.METERED_NO_TOPUP.format(username=html.escape(panel_username)),
            reply_markup=await menu_kb_for(message.chat.id),
        )
        return
    price_per_gb = db.get_effective_price(panel_username)
    if not price_per_gb:
        await state.clear()
        await message.answer(texts.PRICE_NOT_SET, reply_markup=keyboards.main_menu_kb(message.chat.id))
        return

    total_price = round(amount * price_per_gb)
    await state.update_data(
        amount_gb=amount, total_price=total_price, payment_attempt_id=uuid.uuid4().hex
    )
    await state.set_state(TopUp.awaiting_payment)
    sent = await message.answer(
        texts.INVOICE_TEXT.format(gb=amount, price=total_price),
        reply_markup=keyboards.invoice_kb(),
    )
    await state.update_data(payment_quote_message_id=sent.message_id)


@router.callback_query(F.data == "topup_pay", TopUp.awaiting_payment)
async def show_payment_methods(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    if call.message.message_id != data.get("payment_quote_message_id"):
        await call.answer(texts.PAYMENT_PROCESSING, show_alert=True)
        return
    await call.answer()
    sent = await call.message.answer(
        texts.PAYMENT_METHODS_TEXT, reply_markup=keyboards.payment_methods_kb()
    )
    await state.update_data(payment_methods_message_id=sent.message_id)


@router.callback_query(F.data == "pay_method:wallet", TopUp.awaiting_payment)
async def pay_from_wallet(call: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    telegram_id = call.from_user.id
    if telegram_id in _in_flight_payments:
        await call.answer(texts.PAYMENT_PROCESSING, show_alert=True)
        return
    _in_flight_payments.add(telegram_id)
    try:
        data = await state.get_data()
        username, price, gb = data["panel_username"], data["total_price"], data["amount_gb"]
        if await _refuse_nested_topup(call.message, state, telegram_id, username):
            await call.answer()
            return
        operation_id = data.get("payment_attempt_id")
        if not operation_id:
            await call.answer(texts.PAYMENT_PROCESSING, show_alert=True)
            return
        if call.message.message_id != data.get("payment_methods_message_id"):
            await call.answer(texts.PAYMENT_PROCESSING, show_alert=True)
            return

        balance = db.get_wallet_balance(telegram_id)
        if balance < price:
            await call.answer()
            await call.message.answer(
                texts.WALLET_INSUFFICIENT.format(price=price, balance=balance),
                reply_markup=keyboards.wallet_kb(),
            )
            return

        try:
            result = db.complete_topup_purchase(
                telegram_id=telegram_id, username=username, paid_gb=gb, amount=price,
                method="wallet", source_type="wallet_offer", source_id=operation_id,
                wallet_debit=True,
            )
        except ValueError as exc:
            await call.answer()
            await call.message.answer(
                texts.WEEKLY_TOPUP_FAILED.format(error=exc), reply_markup=keyboards.main_menu_kb(call.from_user.id)
            )
            return

        await state.clear()
        db.clear_warning_bucket(username)
        new_gb = bytes_to_gb(result.get("new_traffic_bytes"))
        balance = result["wallet_balance"]

        await call.answer()
        await call.message.answer(
            texts.WALLET_PAID_SUCCESS.format(
                added_gb=gb, username=username, new_gb=new_gb, balance=balance
            ),
            reply_markup=keyboards.main_menu_kb(call.from_user.id),
        )
        channel_reminder.schedule(bot, telegram_id)
        for superadmin_id in settings.superadmin_id_list:
            try:
                await bot.send_message(
                    superadmin_id,
                    f"💼 خرید از کیف پول\n\n▪️ پنل: {username}\n👤 آیدی عددی: {telegram_id}\n"
                    f"📊 حجم: {gb:g} گیگابایت\n💰 مبلغ: {price:,} تومان",
                )
            except Exception:
                continue
    finally:
        _in_flight_payments.discard(telegram_id)


# aiogram runs each update as its own task, so a double-tap on a payment button
# can start two handlers before the first one clears the FSM state. Both credit
# handlers claim the caller before touching the panel, so the second tap gets
# "still processing" instead of a second grant.
_in_flight_payments: set[int] = set()


@router.callback_query(F.data == "pay_method:weekly", TopUp.awaiting_payment)
async def pay_weekly_credit(call: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    telegram_id = call.from_user.id
    if telegram_id in _in_flight_payments:
        await call.answer(texts.PAYMENT_PROCESSING, show_alert=True)
        return
    _in_flight_payments.add(telegram_id)
    try:
        data = await state.get_data()
        username, price, gb = data["panel_username"], data["total_price"], data["amount_gb"]
        if await _refuse_nested_topup(call.message, state, telegram_id, username):
            await call.answer()
            return
        operation_id = data.get("payment_attempt_id")
        if not operation_id or call.message.message_id != data.get("payment_methods_message_id"):
            await call.answer(texts.PAYMENT_PROCESSING, show_alert=True)
            return

        mode = db.get_weekly_mode(username)
        if not mode:
            await call.answer(texts.WEEKLY_NOT_ENABLED, show_alert=True)
            return
        if mode == "consumption":
            await call.answer(texts.CONSUMPTION_NOT_ALLOWED, show_alert=True)
            return

        source_type = "weekly_topup"
        try:
            result = db.complete_topup_purchase(
                telegram_id=telegram_id, username=username, paid_gb=gb, amount=price,
                method="weekly", source_type=source_type, source_id=operation_id,
                credit_debt=True,
            )
        except ValueError as exc:
            await call.answer()
            await call.message.answer(
                texts.WEEKLY_TOPUP_FAILED.format(error=exc), reply_markup=keyboards.main_menu_kb(call.from_user.id)
            )
            return

        await state.clear()
        db.clear_warning_bucket(username)
        debt = result["debt"]
        new_gb = bytes_to_gb(result["new_traffic_bytes"])

        await call.answer()
        await call.message.answer(
            texts.WEEKLY_TOPUP_SUCCESS.format(
                added_gb=gb, username=username, new_gb=new_gb, price=price, debt=debt
            ),
            reply_markup=keyboards.main_menu_kb(call.from_user.id),
        )
        channel_reminder.schedule(bot, telegram_id)
        for superadmin_id in settings.superadmin_id_list:
            try:
                await bot.send_message(
                    superadmin_id,
                    texts.WEEKLY_USED_NOTIFY_SUPERADMIN.format(
                        username=username,
                        telegram_id=telegram_id,
                        added_gb=gb,
                        price=price,
                        debt=debt,
                    ),
                )
            except Exception:
                continue
    finally:
        _in_flight_payments.discard(telegram_id)


@router.callback_query(F.data == "pay_method:consumption", TopUp.awaiting_payment)
async def pay_consumption_credit(call: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    """Grant capacity now and invoice allocations from that capacity on Friday."""
    telegram_id = call.from_user.id
    if telegram_id in _in_flight_payments:
        await call.answer(texts.PAYMENT_PROCESSING, show_alert=True)
        return
    _in_flight_payments.add(telegram_id)
    try:
        data = await state.get_data()
        username, gb = data["panel_username"], data["amount_gb"]
        if await _refuse_nested_topup(call.message, state, telegram_id, username):
            await call.answer()
            return

        if db.get_weekly_mode(username) != "consumption":
            await call.answer(texts.CONSUMPTION_PAY_NOT_ENABLED, show_alert=True)
            return

        try:
            balance = await consumption.grant(telegram_id, username, gb)
        except (BillingDeferred, MarzbanAPIError, RequestException, ValueError):
            await call.answer()
            await call.message.answer(
                texts.CONSUMPTION_GRANT_DEFERRED, reply_markup=keyboards.main_menu_kb(call.from_user.id)
            )
            return

        await state.clear()
        db.clear_warning_bucket(username)
        new_gb = bytes_to_gb(balance)

        await call.answer()
        await call.message.answer(
            texts.CONSUMPTION_TOPUP_SUCCESS.format(
                added_gb=gb, username=username, new_gb=new_gb
            ),
            reply_markup=keyboards.main_menu_kb(call.from_user.id),
        )
        channel_reminder.schedule(bot, telegram_id)
        for superadmin_id in settings.superadmin_id_list:
            try:
                await bot.send_message(
                    superadmin_id,
                    texts.CONSUMPTION_TOPUP_NOTIFY_SUPERADMIN.format(
                        username=username,
                        telegram_id=telegram_id,
                        added_gb=gb,
                    ),
                )
            except Exception:
                continue
    finally:
        _in_flight_payments.discard(telegram_id)


@router.callback_query(F.data == "pay_method:card", TopUp.awaiting_payment)
async def show_card_payment(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    if await _refuse_nested_topup(
        call.message, state, call.from_user.id, data.get("panel_username", "")
    ):
        await call.answer()
        return
    card_number = db.get_setting("card_number")
    if not card_number:
        await call.answer()
        await call.message.answer(texts.CARD_NOT_CONFIGURED)
        return

    await call.answer()
    await state.set_state(TopUp.receipt)
    await send_card_instructions(
        call.message,
        texts.CARD_PAYMENT_INSTRUCTIONS.format(price=data["total_price"], card_number=card_number),
        card_number,
    )


@router.message(TopUp.receipt, ~F.text.in_(ALL_MENU_TEXTS))
async def get_receipt(message: Message, state: FSMContext, bot: Bot) -> None:
    if not message.photo:
        await message.answer(texts.NOT_A_PHOTO)
        return

    data = await state.get_data()
    username = data["panel_username"]
    if await _refuse_nested_topup(message, state, message.from_user.id, username):
        return
    await state.clear()

    target = await owned_panel(message.from_user.id, username)
    if not target:
        await message.answer(
            texts.NOT_LINKED_RETRY, reply_markup=await menu_kb_for(message.from_user.id)
        )
        return

    os.makedirs(settings.media_dir, exist_ok=True)
    receipt_path = os.path.join(settings.media_dir, f"receipt_{uuid.uuid4().hex}.jpg")
    await bot.download(message.photo[-1], destination=receipt_path)

    request_id = db.create_request(
        admin_telegram_id=message.from_user.id,
        admin_username=username,
        requested_gb=data["amount_gb"],
        toman_amount=data["total_price"],
        receipt_path=receipt_path,
    )

    await message.answer(texts.REQUEST_SUBMITTED + texts.RECEIPT_WARNING, reply_markup=keyboards.main_menu_kb(message.from_user.id))

    caption = (
        f"🧾 درخواست شارژ حجم جدید #{request_id}\n"
        f"▪️ پنل: {username}\n"
        f"👤 آیدی عددی: {message.from_user.id}\n"
        f"📊 حجم درخواستی: {data['amount_gb']:g} گیگابایت\n"
        f"💰 مبلغ: {data['total_price']:,} تومان"
    ) + auto_approve.caption_note()
    await notify.send_receipt_to_superadmins(
        bot,
        photo=FSInputFile(receipt_path),
        caption=caption,
        reply_markup=keyboards.approval_kb(request_id, message.from_user.id),
        request_id=request_id,
        kind="topup",
    )
