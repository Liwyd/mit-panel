"""A reseller bot's owner side: top-up receipts, the purchases of new panels,
members, discount codes, settings, the occasion and the mit-seller requests of
their members.

Everything sits behind `HasRole("owner")`. Nothing a callback carries is
trusted: a receipt is looked up with this reseller's id (`topups.get`), a
purchase the same way (`sales.get`), a member through `reseller.member_of` and a
code or a request likewise, so an id forged out of another reseller's world is
simply "not found".
"""

from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from backend.bot import bot_requests, reseller as rs, texts
from backend.bot.reseller import ResellerError
from backend.bot.reseller_bots import delivery, keyboards, sales, topups
from backend.bot.reseller_bots.common import (
    Guard, as_int, brand, drop_markup, edit_quietly, esc, failure_text, own_member, price_text, sale_error_text,
    send_receipt, send_sale_receipt,
)
from backend.bot.reseller_bots.keyboards import MENU_TEXTS, SETTING_KEYS
from backend.bot.reseller_bots.member import support_contact
from backend.bot.reseller_bots.middleware import HasRole
from backend.bot.reseller_bots.states import AddCode, EditSetting, GrantGb, RejectSale
from backend.bot.units import bytes_to_gb

logger = logging.getLogger(__name__)

# A value typed into a setting prompt that clears the setting.
CLEAR_WORDS = {"-", "—", "پاک"}


def _chat(call: CallbackQuery) -> Message | None:
    return call.message if isinstance(call.message, Message) else None


def settings_text(row: dict) -> str:
    low, high = topups.limits(row)
    return texts.RB_SETTINGS_TEXT.format(
        card=esc(row.get("card_number") or "—"),
        holder=esc(row.get("card_holder") or "—"),
        min_gb=f"{row['min_gb']:g}" if row.get("min_gb") else texts.RB_SETTING_DEFAULT.format(value=f"{low:g}"),
        max_gb=f"{row['max_gb']:g}" if row.get("max_gb") else texts.RB_SETTING_DEFAULT.format(value=f"{high:g}"),
        price=price_text(row["price_per_gb"]) if row.get("price_per_gb") else "—",
    )


def occasion_text(row: dict) -> str:
    on = bool(row.get("inherit_occasions"))
    return texts.RB_OCCASION_TEXT.format(
        state=texts.RB_OCCASION_STATE_ON if on else texts.RB_OCCASION_STATE_OFF
    )


def member_text(member: dict) -> str:
    if member.get("locked"):
        status = texts.RB_STATUS_LOCKED
    elif not member.get("is_active"):
        status = texts.RB_STATUS_DISABLED
    else:
        status = texts.RB_STATUS_ACTIVE
    return texts.RB_MEMBER_DETAIL.format(
        username=esc(member["username"]),
        panel=esc(member.get("panel") or "—"),
        remaining_gb=bytes_to_gb(member.get("traffic")),
        initial_gb=bytes_to_gb(member.get("initial_traffic")),
        status=status,
    )


def build(guard: Guard) -> Router:
    router = Router(name="rb_owner")
    router.message.filter(HasRole("owner"))
    router.callback_query.filter(HasRole("owner"))

    def menu():
        return keyboards.owner_menu_kb()

    # ---------------------------------------------------------------- basics

    @router.message(CommandStart())
    async def start(message: Message, state: FSMContext, reseller: dict) -> None:
        await state.clear()
        await message.answer(
            texts.RB_WELCOME_OWNER.format(name=esc(message.from_user.full_name), brand=brand(reseller)),
            reply_markup=menu(),
        )

    @router.message(F.text == texts.BTN_CANCEL)
    async def cancel(message: Message, state: FSMContext) -> None:
        await state.clear()
        await message.answer(texts.RB_CANCELLED, reply_markup=menu())

    # ---------------------------------------------------------------- «🧾 رسیدهای در انتظار»

    @router.message(F.text == texts.BTN_RB_RECEIPTS)
    async def pending_receipts(message: Message, state: FSMContext, bot: Bot, reseller: dict) -> None:
        await state.clear()
        queue = topups.list_pending(reseller["admin_id"])
        if not queue:
            await message.answer(texts.RB_NO_RECEIPTS, reply_markup=menu())
            return
        total = topups.pending_count(reseller["admin_id"])
        await message.answer(texts.RB_RECEIPTS_HEADER.format(shown=len(queue), total=total), reply_markup=menu())
        for topup in queue:
            await send_receipt(bot, message.chat.id, topup)

    async def review(call: CallbackQuery, bot: Bot, row: dict, approve: bool) -> None:
        topup_id = as_int(call.data.partition(":")[2])
        topup = topups.get(row["admin_id"], topup_id) if topup_id is not None else None
        if topup is None:
            await call.answer(texts.RB_RECEIPT_GONE, show_alert=True)
            return
        if topup_id in guard.reviews:
            await call.answer(texts.RB_WORKING, show_alert=True)
            return
        guard.reviews.add(topup_id)
        try:
            await _review(call, bot, row, topup, approve)
        finally:
            guard.reviews.discard(topup_id)

    async def _review(call: CallbackQuery, bot: Bot, row: dict, topup: dict, approve: bool) -> None:
        user_id = int(topup["telegram_id"])
        if approve:
            try:
                done, grant = topups.approve(row["admin_id"], topup["id"])
            except topups.TopupError as exc:
                await call.answer(
                    texts.RB_RECEIPT_ALREADY if exc.code == "already_reviewed" else texts.RB_RECEIPT_GONE,
                    show_alert=True,
                )
                await drop_markup(_chat(call))
                return
            except ResellerError as exc:
                # The panel is no longer theirs to top up: leave the receipt open so
                # it can still be rejected.
                await call.answer(failure_text(exc)[:190], show_alert=True)
                return
            await call.answer(texts.RB_APPROVED_TOAST)
            await drop_markup(_chat(call))
            if _chat(call):
                await _chat(call).answer(texts.RB_APPROVED_OWNER.format(
                    id=topup["id"], username=esc(topup.get("username") or "—"), gb=topup["gb"],
                    new_gb=bytes_to_gb(grant["new_traffic_bytes"]),
                ))
            await _tell(bot, user_id, texts.RB_APPROVED_MEMBER.format(
                gb=topup["gb"], username=esc(topup.get("username") or "—"),
                new_gb=bytes_to_gb(grant["new_traffic_bytes"]),
            ))
            return
        try:
            topups.reject(row["admin_id"], topup["id"])
        except topups.TopupError:
            await call.answer(texts.RB_RECEIPT_ALREADY, show_alert=True)
            await drop_markup(_chat(call))
            return
        await call.answer(texts.RB_REJECTED_TOAST)
        await drop_markup(_chat(call))
        await _tell(bot, user_id, texts.RB_REJECTED_MEMBER.format(id=topup["id"], brand=brand(row)))

    @router.callback_query(F.data.startswith("rbt_ok:"))
    async def approve_receipt(call: CallbackQuery, bot: Bot, reseller: dict) -> None:
        await review(call, bot, reseller, True)

    @router.callback_query(F.data.startswith("rbt_no:"))
    async def reject_receipt(call: CallbackQuery, bot: Bot, reseller: dict) -> None:
        await review(call, bot, reseller, False)

    async def _tell(bot: Bot, chat_id: int, text: str, **kwargs) -> bool:
        try:
            await bot.send_message(chat_id, text, **kwargs)
            return True
        except Exception as exc:
            logger.warning("could not message %s: %s", chat_id, exc)
            return False

    # ---------------------------------------------------------------- «🛍 خریدهای در انتظار»

    @router.message(F.text == texts.BTN_RB_SALES)
    async def pending_sales(message: Message, state: FSMContext, bot: Bot, reseller: dict) -> None:
        await state.clear()
        queue = sales.list_pending(reseller["admin_id"])
        if not queue:
            await message.answer(texts.RB_NO_SALES, reply_markup=menu())
            return
        total = sales.pending_count(reseller["admin_id"])
        await message.answer(texts.RB_SALES_HEADER.format(shown=len(queue), total=total), reply_markup=menu())
        for sale in queue:
            await send_sale_receipt(bot, message.chat.id, sale)

    def _sale_for(call: CallbackQuery, row: dict) -> dict | None:
        """The sale a button names, only if it is THIS reseller's."""
        sale_id = as_int(call.data.partition(":")[2])
        return sales.get(row["admin_id"], sale_id) if sale_id is not None else None

    @router.callback_query(F.data.startswith("rbn_ok:"))
    async def approve_sale(call: CallbackQuery, state: FSMContext, bot: Bot, reseller: dict) -> None:
        sale = _sale_for(call, reseller)
        if sale is None:
            await call.answer(texts.RB_SALE_GONE, show_alert=True)
            return
        if sale["status"] != sales.PENDING:
            await call.answer(
                texts.RB_WORKING if sale["status"] == sales.APPROVING else texts.RB_SALE_ALREADY, show_alert=True
            )
            if sale["status"] != sales.APPROVING:
                await drop_markup(_chat(call))
            return
        if sale["id"] in guard.sales:
            await call.answer(texts.RB_WORKING, show_alert=True)
            return
        if await state.get_state() == RejectSale.reason.state:
            await state.clear()  # whatever is typed next is not the reason of a rejection any more
        guard.sales.add(sale["id"])
        try:
            # Telegram lets a callback be answered only for a short while and a
            # panel takes longer to make: answer now, report in messages.
            await call.answer(texts.RB_WORKING)
            try:
                outcome = await sales.approve(reseller["admin_id"], sale["id"])
            except sales.SaleError as exc:
                if exc.code == "insufficient":
                    # Nothing was claimed: the purchase stays pending, so the
                    # buttons stay too and a later approval works.
                    await _tell(bot, call.from_user.id, texts.RS_SALE_SHORT_OWNER.format(
                        id=sale["id"], gb=sale["gb"], missing=(exc.missing_bytes or 0) / rs.GB,
                    ))
                    return
                await drop_markup(_chat(call))  # lost the race to another tap or process
                await _tell(bot, call.from_user.id, texts.RB_SALE_ALREADY)
                return
        finally:
            guard.sales.discard(sale["id"])
        await drop_markup(_chat(call))
        await _report_sale(bot, call.from_user.id, reseller, outcome)

    async def _report_sale(bot: Bot, owner_id: int, row: dict, outcome: sales.Outcome) -> None:
        sale = outcome.sale
        buyer_id = int(sale["telegram_id"])
        if outcome.status == sales.APPROVED:
            # The buyer: login, the reseller's link buttons, then the member menu
            # (they are a member now; their keyboard is still the guest's).
            delivered = await delivery.hand_over_login(
                bot, row, buyer_id, username=sale["username"], password=outcome.password, gb=sale["gb"],
                menu=keyboards.member_menu_kb(),
            )
            text = texts.RB_SALE_APPROVED_OWNER.format(id=sale["id"], username=esc(sale["username"]), gb=sale["gb"])
            if not delivered:
                # The buyer cannot be reached from here: the reseller hands the login over.
                text += texts.RB_SALE_NOT_SENT_OWNER
            await _tell(bot, owner_id, text)
            await delivery.show_owner_login(
                bot, row, owner_id, buyer_id=buyer_id, username=sale["username"], password=outcome.password,
                gb=sale["gb"], panel=outcome.panel,
            )
            outcome.password = ""
            return
        await _tell(bot, owner_id, texts.RB_SALE_FAILED_OWNER.format(
            id=sale["id"], error=sale_error_text(outcome.code, outcome.error),
        ))
        contact = support_contact(row)
        await _tell(bot, buyer_id, texts.RB_SALE_FAILED_BUYER.format(
            id=sale["id"], brand=brand(row),
            contact=texts.RB_SALE_CONTACT.format(contact=contact) if contact else "",
        ))

    @router.callback_query(F.data.startswith("rbn_no:"))
    async def reject_sale_ask(call: CallbackQuery, state: FSMContext, reseller: dict) -> None:
        sale = _sale_for(call, reseller)
        if sale is None:
            await call.answer(texts.RB_SALE_GONE, show_alert=True)
            return
        if sale["status"] != sales.PENDING:
            await call.answer(
                texts.RB_WORKING if sale["status"] == sales.APPROVING else texts.RB_SALE_ALREADY, show_alert=True
            )
            if sale["status"] != sales.APPROVING:
                await drop_markup(_chat(call))
            return
        if _chat(call) is None:
            await call.answer()
            return
        await call.answer()
        await state.set_state(RejectSale.reason)
        await state.update_data(
            sale_id=sale["id"], receipt_chat=_chat(call).chat.id, receipt_message=_chat(call).message_id
        )
        await _chat(call).answer(
            texts.RB_SALE_ASK_REASON.format(id=sale["id"]), reply_markup=keyboards.sale_reason_kb(sale["id"])
        )

    @router.callback_query(F.data.startswith("rbn_sk:"))
    async def reject_sale_skip(call: CallbackQuery, state: FSMContext, bot: Bot, reseller: dict) -> None:
        sale_id = as_int(call.data.partition(":")[2])
        data = await state.get_data() if await state.get_state() == RejectSale.reason.state else {}
        if await state.get_state() == RejectSale.reason.state:
            await state.clear()
        if sale_id is None:
            await call.answer(texts.RB_SALE_GONE, show_alert=True)
            return
        await call.answer()
        await drop_markup(_chat(call))
        await finish_reject(bot, call.from_user.id, reseller, sale_id, None, data)

    @router.message(RejectSale.reason, F.text, ~F.text.in_(MENU_TEXTS))
    async def reject_sale_reason(message: Message, state: FSMContext, bot: Bot, reseller: dict) -> None:
        data = await state.get_data()
        await state.clear()
        sale_id = as_int(data.get("sale_id"))
        if sale_id is None:
            await message.answer(texts.RB_SALE_GONE, reply_markup=menu())
            return
        await finish_reject(bot, message.from_user.id, reseller, sale_id, message.text.strip()[:200] or None, data)

    async def finish_reject(bot: Bot, owner_id: int, row: dict, sale_id: int, reason: str | None, data: dict) -> None:
        if sale_id in guard.sales:
            await _tell(bot, owner_id, texts.RB_WORKING)
            return
        guard.sales.add(sale_id)
        try:
            try:
                sale = sales.reject(row["admin_id"], sale_id)
            except sales.SaleError as exc:
                await _tell(bot, owner_id, texts.RB_SALE_ALREADY if exc.code == "already_reviewed" else texts.RB_SALE_GONE)
                return
        finally:
            guard.sales.discard(sale_id)
        if data.get("receipt_chat") and data.get("receipt_message"):
            try:
                await bot.edit_message_reply_markup(
                    chat_id=data["receipt_chat"], message_id=data["receipt_message"], reply_markup=None
                )
            except Exception:
                pass
        await _tell(bot, owner_id, texts.RB_SALE_REJECTED_OWNER.format(id=sale["id"]), reply_markup=menu())
        await _tell(bot, int(sale["telegram_id"]), texts.RB_SALE_REJECTED_BUYER.format(
            id=sale["id"], brand=brand(row),
            reason=texts.RB_SALE_REASON_LINE.format(reason=esc(reason)) if reason else "",
        ))

    # ---------------------------------------------------------------- «👥 ادمین‌ها»

    @router.message(F.text == texts.BTN_RB_MEMBERS)
    async def members_list(message: Message, state: FSMContext, reseller: dict) -> None:
        await state.clear()
        rows = rs.members(reseller["admin_id"])
        if not rows:
            await message.answer(texts.RB_NO_MEMBERS, reply_markup=menu())
            return
        await message.answer(texts.RB_MEMBERS_TITLE.format(count=len(rows)), reply_markup=keyboards.members_kb(rows))

    @router.callback_query(F.data.startswith("rbm_pg:"))
    async def members_page(call: CallbackQuery, reseller: dict) -> None:
        await call.answer()
        rows = rs.members(reseller["admin_id"])
        page = as_int(call.data.partition(":")[2]) or 0
        if not rows:
            await edit_quietly(_chat(call), texts.RB_NO_MEMBERS)
            return
        await edit_quietly(
            _chat(call), texts.RB_MEMBERS_TITLE.format(count=len(rows)), reply_markup=keyboards.members_kb(rows, page)
        )

    async def show_member(call: CallbackQuery, row: dict, member_id) -> dict | None:
        """Resolve the member of THIS reseller; say so and stop when it is not one."""
        member = own_member(row, member_id)
        if member is None:
            await call.answer(texts.RB_MEMBER_GONE, show_alert=True)
            return None
        return next((m for m in rs.members(row["admin_id"]) if m["admin_id"] == member["admin_id"]), member)

    async def render_member(call: CallbackQuery, member: dict) -> None:
        await edit_quietly(_chat(call), member_text(member), reply_markup=keyboards.member_actions_kb(member))

    @router.callback_query(F.data.startswith("rbm:"))
    async def open_member(call: CallbackQuery, reseller: dict) -> None:
        member = await show_member(call, reseller, call.data.partition(":")[2])
        if member is None:
            return
        await call.answer()
        await render_member(call, member)

    async def member_action(call: CallbackQuery, row: dict, action) -> None:
        member = await show_member(call, row, call.data.partition(":")[2])
        if member is None:
            return
        try:
            await action(row["admin_id"], member["admin_id"])
        except ResellerError as exc:
            await call.answer(failure_text(exc)[:190], show_alert=True)
            return
        await call.answer(texts.RB_DONE)
        fresh = await show_member(call, row, member["admin_id"])
        if fresh is not None:
            await render_member(call, fresh)

    async def _enable(reseller_id: int, member_id: int) -> None:
        rs.set_member_active(reseller_id, member_id, True)

    async def _disable(reseller_id: int, member_id: int) -> None:
        rs.set_member_active(reseller_id, member_id, False)

    @router.callback_query(F.data.startswith("rbm_lk:"))
    async def lock_member(call: CallbackQuery, reseller: dict) -> None:
        await member_action(call, reseller, rs.lock_member)

    @router.callback_query(F.data.startswith("rbm_ul:"))
    async def unlock_member(call: CallbackQuery, reseller: dict) -> None:
        await member_action(call, reseller, rs.unlock_member)

    @router.callback_query(F.data.startswith("rbm_en:"))
    async def enable_member(call: CallbackQuery, reseller: dict) -> None:
        await member_action(call, reseller, _enable)

    @router.callback_query(F.data.startswith("rbm_di:"))
    async def disable_member(call: CallbackQuery, reseller: dict) -> None:
        await member_action(call, reseller, _disable)

    @router.callback_query(F.data.startswith("rbm_gr:"))
    async def grant_ask(call: CallbackQuery, state: FSMContext, reseller: dict) -> None:
        member = await show_member(call, reseller, call.data.partition(":")[2])
        if member is None or _chat(call) is None:
            return
        await call.answer()
        await state.set_state(GrantGb.amount)
        await state.update_data(admin_id=member["admin_id"])
        await _chat(call).answer(
            texts.RB_ASK_GRANT_GB.format(username=esc(member["username"])), reply_markup=keyboards.cancel_kb()
        )

    @router.message(GrantGb.amount, F.text, ~F.text.in_(MENU_TEXTS))
    async def grant_amount(message: Message, state: FSMContext, bot: Bot, reseller: dict) -> None:
        gb = topups.parse_number(message.text)
        if gb is None or gb > rs.MAX_GB:
            await message.answer(texts.RB_GRANT_INVALID)
            return
        data = await state.get_data()
        member = own_member(reseller, data.get("admin_id"))
        await state.clear()
        if member is None:
            await message.answer(texts.RB_MEMBER_GONE, reply_markup=menu())
            return
        try:
            result = rs.grant_volume(reseller["admin_id"], member["admin_id"], gb)
        except ResellerError as exc:
            await message.answer(failure_text(exc), reply_markup=menu())
            return
        await message.answer(
            texts.RB_GRANTED_OWNER.format(
                username=esc(member["username"]), gb=gb, new_gb=bytes_to_gb(result["new_traffic_bytes"])
            ),
            reply_markup=menu(),
        )
        if member.get("telegram_id"):
            await _tell(bot, int(member["telegram_id"]), texts.RB_GRANTED_MEMBER.format(
                gb=gb, username=esc(member["username"]), new_gb=bytes_to_gb(result["new_traffic_bytes"])))

    # ---------------------------------------------------------------- «🏷 کدهای تخفیف»

    @router.message(F.text == texts.BTN_RB_CODES)
    async def codes_list(message: Message, state: FSMContext, reseller: dict) -> None:
        await state.clear()
        codes = rs.list_codes(reseller["admin_id"])
        await message.answer(
            texts.RB_CODES_TITLE.format(count=len(codes)) if codes else texts.RB_NO_CODES,
            reply_markup=keyboards.codes_kb(codes),
        )

    @router.callback_query(F.data.startswith("rbc_pg:"))
    async def codes_page(call: CallbackQuery, reseller: dict) -> None:
        await call.answer()
        codes = rs.list_codes(reseller["admin_id"])
        page = as_int(call.data.partition(":")[2]) or 0
        await edit_quietly(
            _chat(call), texts.RB_CODES_TITLE.format(count=len(codes)) if codes else texts.RB_NO_CODES,
            reply_markup=keyboards.codes_kb(codes, page),
        )

    def _code(row: dict, raw: str) -> dict | None:
        wanted = raw.upper()
        return next((c for c in rs.list_codes(row["admin_id"]) if c["code"] == wanted), None)

    def code_text(code: dict) -> str:
        return texts.RB_CODE_DETAIL.format(
            code=esc(code["code"]), percent=code["percent"], uses=code["uses"],
            state=texts.RB_CODE_ON if code["enabled"] else texts.RB_CODE_OFF,
        )

    @router.callback_query(F.data.startswith("rbc:"))
    async def open_code(call: CallbackQuery, reseller: dict) -> None:
        code = _code(reseller, call.data.partition(":")[2])
        if code is None:
            await call.answer(texts.RB_CODE_GONE, show_alert=True)
            return
        await call.answer()
        await edit_quietly(_chat(call), code_text(code), reply_markup=keyboards.code_actions_kb(code))

    @router.callback_query(F.data.startswith("rbc_t:"))
    async def toggle_code(call: CallbackQuery, reseller: dict) -> None:
        code = _code(reseller, call.data.partition(":")[2])
        if code is None:
            await call.answer(texts.RB_CODE_GONE, show_alert=True)
            return
        try:
            code = rs.update_code(reseller["admin_id"], code["code"], enabled=not code["enabled"])
        except ResellerError as exc:
            await call.answer(failure_text(exc)[:190], show_alert=True)
            return
        await call.answer(texts.RB_DONE)
        await edit_quietly(_chat(call), code_text(code), reply_markup=keyboards.code_actions_kb(code))

    @router.callback_query(F.data.startswith("rbc_d:"))
    async def delete_code(call: CallbackQuery, reseller: dict) -> None:
        code = _code(reseller, call.data.partition(":")[2])
        if code is None:
            await call.answer(texts.RB_CODE_GONE, show_alert=True)
            return
        try:
            rs.delete_code(reseller["admin_id"], code["code"])
        except ResellerError as exc:
            await call.answer(failure_text(exc)[:190], show_alert=True)
            return
        await call.answer(texts.RB_DONE)
        codes = rs.list_codes(reseller["admin_id"])
        await edit_quietly(
            _chat(call), texts.RB_CODES_TITLE.format(count=len(codes)) if codes else texts.RB_NO_CODES,
            reply_markup=keyboards.codes_kb(codes),
        )

    @router.callback_query(F.data == "rbc_add")
    async def add_code_start(call: CallbackQuery, state: FSMContext) -> None:
        if _chat(call) is None:
            await call.answer()
            return
        await call.answer()
        await state.set_state(AddCode.code)
        await _chat(call).answer(texts.RB_ASK_CODE_NAME, reply_markup=keyboards.cancel_kb())

    @router.message(AddCode.code, F.text, ~F.text.in_(MENU_TEXTS))
    async def add_code_name(message: Message, state: FSMContext) -> None:
        try:
            code = rs.clean_code(message.text)
        except ResellerError:
            await message.answer(texts.RB_CODE_NAME_INVALID)
            return
        await state.update_data(code=code)
        await state.set_state(AddCode.percent)
        await message.answer(texts.RB_ASK_CODE_PERCENT.format(code=esc(code)), reply_markup=keyboards.cancel_kb())

    @router.message(AddCode.percent, F.text, ~F.text.in_(MENU_TEXTS))
    async def add_code_percent(message: Message, state: FSMContext, reseller: dict) -> None:
        number = topups.parse_number(message.text)
        if number is None or number != int(number) or not 1 <= number <= 90:
            await message.answer(texts.RB_CODE_PERCENT_INVALID)
            return
        data = await state.get_data()
        await state.clear()
        try:
            created = rs.add_code(reseller["admin_id"], data.get("code") or "", int(number))
        except ResellerError as exc:
            await message.answer(failure_text(exc), reply_markup=menu())
            return
        await message.answer(
            texts.RB_CODE_ADDED.format(code=esc(created["code"]), percent=created["percent"]), reply_markup=menu()
        )

    # ---------------------------------------------------------------- «⚙️ تنظیمات»

    @router.message(F.text == texts.BTN_RB_SETTINGS)
    async def settings_screen(message: Message, state: FSMContext, reseller: dict) -> None:
        await state.clear()
        await message.answer(settings_text(reseller), reply_markup=keyboards.settings_kb())

    @router.callback_query(F.data.startswith("rbs:"))
    async def setting_ask(call: CallbackQuery, state: FSMContext) -> None:
        key = call.data.partition(":")[2]
        if key not in SETTING_KEYS or _chat(call) is None:
            await call.answer()
            return
        await call.answer()
        await state.set_state(EditSetting.value)
        await state.update_data(key=key)
        await _chat(call).answer(texts.RB_SETTING_PROMPTS[key], reply_markup=keyboards.cancel_kb())

    @router.message(EditSetting.value, F.text, ~F.text.in_(MENU_TEXTS))
    async def setting_value(message: Message, state: FSMContext, reseller: dict) -> None:
        key = (await state.get_data()).get("key")
        if key not in SETTING_KEYS:
            await state.clear()
            await message.answer(texts.RB_CANCELLED, reply_markup=menu())
            return
        raw = message.text.strip()
        if raw in CLEAR_WORDS:
            value = None
        elif key in ("min_gb", "max_gb", "price_per_gb"):
            value = topups.parse_number(raw)
            if value is None:
                await message.answer(texts.RB_SETTING_NUMBER_INVALID)
                return
        else:
            value = raw
        try:
            updated = rs.update_settings(reseller["admin_id"], {key: value})
        except ResellerError as exc:
            await message.answer(failure_text(exc))  # stays in the state: type another value
            return
        await state.clear()
        fresh = rs.get_active(reseller["admin_id"]) or dict(reseller, **updated)
        await message.answer(texts.RB_SETTING_SAVED, reply_markup=menu())
        await message.answer(settings_text(fresh), reply_markup=keyboards.settings_kb())

    # ---------------------------------------------------------------- «🎉 مناسبت»

    @router.message(F.text == texts.BTN_RB_OCCASION)
    async def occasion_screen(message: Message, state: FSMContext, reseller: dict) -> None:
        await state.clear()
        await message.answer(
            occasion_text(reseller), reply_markup=keyboards.occasion_kb(bool(reseller.get("inherit_occasions")))
        )

    @router.callback_query(F.data == "rbo_t")
    async def occasion_toggle(call: CallbackQuery, state: FSMContext, reseller: dict) -> None:
        # Always from the stored row, not from the screen the tap came from: a
        # second tap on a stale message must not flip it back by accident.
        current = rs.get_active(reseller["admin_id"]) or reseller
        try:
            rs.update_settings(reseller["admin_id"], {"inherit_occasions": not current.get("inherit_occasions")})
        except ResellerError as exc:
            await call.answer(failure_text(exc)[:190], show_alert=True)
            return
        await call.answer(texts.RB_DONE)
        fresh = rs.get_active(reseller["admin_id"]) or current
        await edit_quietly(
            _chat(call), occasion_text(fresh),
            reply_markup=keyboards.occasion_kb(bool(fresh.get("inherit_occasions"))),
        )

    # ---------------------------------------------------------------- «🤖 درخواست‌های ربات»

    @router.message(F.text == texts.BTN_RB_BOT_REQUESTS)
    async def bot_requests_list(message: Message, state: FSMContext, reseller: dict) -> None:
        await state.clear()
        pending = bot_requests.pending_for(reseller["admin_id"])
        if not pending:
            await message.answer(texts.RB_NO_BOT_REQUESTS, reply_markup=menu())
            return
        await message.answer(texts.RB_BOT_REQUESTS_HEADER.format(count=len(pending)), reply_markup=menu())
        for req in pending[:20]:
            name = bot_requests.display_name(int(req["telegram_id"]), req.get("username"))
            await message.answer(
                texts.RB_BOTREQ_REVIEW.format(name=esc(name), telegram_id=req["telegram_id"]),
                reply_markup=keyboards.bot_request_kb(req["id"]),
            )

    async def decide_request(call: CallbackQuery, bot: Bot, row: dict, approve: bool) -> None:
        request_id = as_int(call.data.partition(":")[2])
        if request_id is None or request_id in guard.requests:
            await call.answer(texts.RB_WORKING if request_id else texts.RB_BOTREQ_GONE, show_alert=True)
            return
        guard.requests.add(request_id)
        try:
            handled = await (bot_requests.approve if approve else bot_requests.reject)(
                row["admin_id"], request_id, via=bot
            )
        finally:
            guard.requests.discard(request_id)
        await drop_markup(_chat(call))
        if not handled:
            await call.answer(texts.RB_BOTREQ_GONE, show_alert=True)
            return
        await call.answer(texts.RB_BOTREQ_APPROVED if approve else texts.RB_BOTREQ_REJECTED_TOAST)

    @router.callback_query(F.data.startswith("rbq_ok:"))
    async def approve_request(call: CallbackQuery, bot: Bot, reseller: dict) -> None:
        await decide_request(call, bot, reseller, True)

    @router.callback_query(F.data.startswith("rbq_no:"))
    async def reject_request(call: CallbackQuery, bot: Bot, reseller: dict) -> None:
        await decide_request(call, bot, reseller, False)

    return router
