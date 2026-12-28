"""Superadmin-facing: configure the per-GB price, the card-to-card number, the
force-join channel, admin creation, panel creation, and per-admin pricing."""

from __future__ import annotations

import html
import math
import logging
import uuid
from collections import deque

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from backend.bot import auto_approve, bills, digest, keyboards, sales, texts, validation
from backend.bot import access_lock, metering, reseller
from backend.bot.filters import SuperadminFilter
from backend.bot.invoices import describe_due, due_at_for
from backend.bot.nav import ALL_MENU_TEXTS, menu_kb_for, remember_section, superadmin_kb
from backend.bot.states import (
    ClearAdminPrice,
    CreateAdmin,
    CreatePanel,
    DeleteAdmin,
    GrantTraffic,
    GrantWallet,
    MarkObserver,
    NewInvoice,
    PanelHistory,
    PanelNote,
    ReferralManage,
    SetAdminPrice,
    SetCardNumber,
    SetForceJoinChannel,
    SetPricePerGb,
    TogglePaymentMode,
    UnmarkObserver,
    UnlockAdmin,
)
from backend.bot import db
from backend.bot.billing import apply_wallet_to_debts
from backend.bot.config import bot_config as settings
from backend.bot.panel_client import PanelClientError
from backend.bot import panel_client
from backend.bot.units import bytes_to_gb
from backend.db.engin import sessionLocal
from backend.db import crud
from backend.utils import mitseller

router = Router(name="admin_settings")
router.message.filter(SuperadminFilter())
router.callback_query.filter(SuperadminFilter())
logger = logging.getLogger(__name__)
_recent_invoice_keys = deque(maxlen=2048)


@router.callback_query(F.data.startswith("finunlock:"))
async def unlock_from_lock_notice(call: CallbackQuery, bot: Bot) -> None:
    """One-tap override is scoped to the exact current financial lock."""
    if call.from_user.id not in settings.superadmin_id_list:
        await call.answer(texts.FINANCIAL_UNLOCK_DENIED, show_alert=True)
        return
    parts = (call.data or "").split(":")
    if len(parts) != 3 or not parts[1] or not parts[2]:
        await call.answer(texts.FINANCIAL_UNLOCK_STALE, show_alert=True)
        return
    _, raw_admin_id, token = parts
    try:
        admin_id = int(raw_admin_id)
        if not 0 < admin_id < 2**63:
            raise ValueError
    except ValueError:
        await call.answer(texts.FINANCIAL_UNLOCK_STALE, show_alert=True)
        return
    with sessionLocal() as session:
        admin_obj = crud.get_admin_by_id(session, admin_id)
    if admin_obj is None:
        await call.answer(texts.FINANCIAL_UNLOCK_STALE, show_alert=True)
        return
    username = admin_obj.username
    status = await access_lock.unlock_notified_financial_lock(bot, username, token)
    if status == "unlocked":
        await call.answer(texts.FINANCIAL_UNLOCK_DONE.format(username=username))
        try:
            await call.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
    else:
        await call.answer(texts.FINANCIAL_UNLOCK_STALE, show_alert=True)


async def _prompt(state, message, text, **kwargs):
    sent = await message.answer(text, **kwargs)
    if sent is not None:
        await state.update_data(prompt_message_id=sent.message_id)


async def _current_prompt(call, data):
    expected = data.get("prompt_message_id")
    if expected is not None and getattr(call.message, "message_id", None) != expected:
        await call.answer(texts.STALE_ACTION, show_alert=True)
        return False
    return True


_SECTIONS = {
    texts.BTN_SEC_PANELS: (texts.SECTION_PANELS, "panels"),
    texts.BTN_SEC_FINANCE: (texts.SECTION_FINANCE, "finance"),
    texts.BTN_SEC_USERS: (texts.SECTION_USERS, "users"),
    texts.BTN_SEC_SETTINGS: (texts.SECTION_SETTINGS, "settings"),
    texts.BTN_TUTORIALS: (texts.SECTION_TUTORIALS, "tutorials"),
}


@router.message(F.text.in_(_SECTIONS))
async def open_section(message: Message, state: FSMContext) -> None:
    # Leaving a half-finished flow by tapping a section is a deliberate exit, so
    # drop the state rather than letting the next answer land in it.
    await state.clear()
    prompt, section = _SECTIONS[message.text]
    remember_section(message.from_user.id, section)
    await message.answer(prompt, reply_markup=superadmin_kb(message.from_user.id))


@router.message(F.text == texts.BTN_SET_PRICE)
async def start_set_price(message: Message, state: FSMContext) -> None:
    await state.set_state(SetPricePerGb.value)
    await message.answer(texts.ASK_PRICE_PER_GB, reply_markup=keyboards.cancel_kb())


@router.message(SetPricePerGb.value, ~F.text.in_(ALL_MENU_TEXTS))
async def finish_set_price(message: Message, state: FSMContext) -> None:
    await state.clear()
    raw = (message.text or "").strip().replace(",", "")
    try:
        price = float(raw)
        if price <= 0:
            raise ValueError
    except ValueError:
        await message.answer(texts.INVALID_PRICE, reply_markup=superadmin_kb(message.from_user.id))
        return
    db.set_setting("price_per_gb", str(price))
    await message.answer(
        texts.PRICE_SET_CONFIRM.format(price=int(price)), reply_markup=superadmin_kb(message.from_user.id)
    )


@router.message(F.text == texts.BTN_SET_CARD)
async def start_set_card(message: Message, state: FSMContext) -> None:
    await state.set_state(SetCardNumber.value)
    await message.answer(texts.ASK_CARD_NUMBER, reply_markup=keyboards.cancel_kb())


@router.message(SetCardNumber.value, ~F.text.in_(ALL_MENU_TEXTS))
async def finish_set_card(message: Message, state: FSMContext) -> None:
    await state.clear()
    card_number = (message.text or "").strip()
    if not card_number:
        await message.answer(texts.INVALID_CARD_NUMBER, reply_markup=superadmin_kb(message.from_user.id))
        return
    db.set_setting("card_number", card_number)
    await message.answer(texts.CARD_SET_CONFIRM, reply_markup=superadmin_kb(message.from_user.id))


@router.message(F.text == texts.BTN_SET_FORCE_JOIN_CHANNEL)
async def start_set_channel(message: Message, state: FSMContext) -> None:
    await state.set_state(SetForceJoinChannel.value)
    await message.answer(texts.ASK_FORCE_JOIN_CHANNEL, reply_markup=keyboards.cancel_kb())


async def _report_channel_access(message: Message, bot: Bot, channel: str) -> None:
    """Say whether the gate can actually work.

    The middleware deliberately fails open when it can't read the channel, so a
    bot that isn't an admin there lets everyone straight through — silently. The
    superadmin needs to hear about that at the moment they configure it, not
    discover it from users who never got asked to join.
    """
    try:
        await bot.get_chat_member(channel, bot.id)
    except Exception as exc:
        await message.answer(
            texts.FORCE_JOIN_BOT_NOT_ADMIN.format(channel=channel, error=exc),
            reply_markup=superadmin_kb(message.from_user.id),
        )
        return
    await message.answer(texts.FORCE_JOIN_CHECK_OK.format(channel=channel))


@router.message(SetForceJoinChannel.value, ~F.text.in_(ALL_MENU_TEXTS))
async def finish_set_channel(message: Message, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    channel = (message.text or "").strip()
    if not channel.startswith("@"):
        await message.answer(texts.INVALID_CHANNEL, reply_markup=superadmin_kb(message.from_user.id))
        return
    db.set_setting("force_join_channel", channel)
    await message.answer(
        texts.FORCE_JOIN_CHANNEL_SET.format(channel=channel),
        reply_markup=superadmin_kb(message.from_user.id),
    )
    await _report_channel_access(message, bot, channel)


@router.message(F.text == texts.BTN_TOGGLE_FORCE_JOIN)
async def toggle_force_join(message: Message, bot: Bot) -> None:
    channel = db.get_setting("force_join_channel")
    currently_on = db.get_setting("force_join_enabled") == "1"
    if not currently_on and not channel:
        await message.answer(texts.FORCE_JOIN_NO_CHANNEL_YET)
        return
    db.set_setting("force_join_enabled", "0" if currently_on else "1")
    await message.answer(
        texts.FORCE_JOIN_ENABLED_OFF if currently_on else texts.FORCE_JOIN_ENABLED_ON
    )
    if not currently_on:
        await _report_channel_access(message, bot, channel)


@router.message(F.text == texts.BTN_TOGGLE_CHANNEL_REMINDER)
async def toggle_channel_reminder(message: Message) -> None:
    from backend.bot import channel_reminder

    turning_on = not channel_reminder.is_enabled()
    channel_reminder.set_enabled(turning_on)
    if not turning_on:
        await message.answer(texts.CHANNEL_REMINDER_OFF)
        return
    channel = db.get_setting("force_join_channel")
    await message.answer(
        texts.CHANNEL_REMINDER_ON.format(channel=channel)
        if channel else texts.CHANNEL_REMINDER_ON_NO_CHANNEL
    )


@router.message(F.text == texts.BTN_ALL_PANELS)
async def list_all_panels(message: Message) -> None:
    try:
        admins = await panel_client.list_all_admins()
    except PanelClientError as exc:
        await message.answer(texts.SYNC_FAILED.format(error=exc))
        return
    if not admins:
        await message.answer(texts.NO_PANELS)
        return

    header = texts.ALL_PANELS_HEADER.format(count=len(admins))
    chunks: list[str] = []
    note_admins = []
    current = header
    for a in admins:
        if a.get("telegram_id"):
            db.ensure_panel_metadata(a["telegram_id"], [a["username"]])
        note_admins.append(a)
        line = texts.ADMIN_PANEL_LINE.format(
            username=a["username"],
            status="" if a.get("is_active") else texts.PANEL_INACTIVE_MARK,
            remaining_gb=bytes_to_gb(a.get("traffic")),
            initial_gb=bytes_to_gb(a.get("initial_traffic")),
            telegram_id=a.get("telegram_id") or "—",
        )
        if len(current) + len(line) > 3500:
            chunks.append(current)
            current = ""
        current += line
    chunks.append(current)

    for chunk in chunks:
        await message.answer(chunk)
    if note_admins:
        await message.answer(
            texts.CHOOSE_PANEL_NOTE,
            reply_markup=keyboards.admin_panel_note_picker_kb(note_admins),
        )


@router.message(F.text == texts.BTN_GRANT_TRAFFIC)
async def start_grant(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(GrantTraffic.username)
    await message.answer(texts.ASK_GRANT_USERNAME, reply_markup=keyboards.cancel_kb())


@router.message(GrantTraffic.username, ~F.text.in_(ALL_MENU_TEXTS))
async def get_grant_username(message: Message, state: FSMContext) -> None:
    username = (message.text or "").strip()
    if not username:
        await message.answer(texts.ASK_GRANT_USERNAME, reply_markup=keyboards.cancel_kb())
        return
    await state.update_data(grant_username=username)
    await state.set_state(GrantTraffic.amount)
    await message.answer(
        texts.ASK_GRANT_AMOUNT.format(username=html.escape(username)), reply_markup=keyboards.cancel_kb()
    )


@router.message(GrantTraffic.amount, ~F.text.in_(ALL_MENU_TEXTS))
async def finish_grant(message: Message, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    username = data.get("grant_username")
    if not username:
        await message.answer(texts.ASK_GRANT_USERNAME, reply_markup=keyboards.cancel_kb())
        return
    raw = (message.text or "").strip().replace(",", ".")
    try:
        amount = float(raw)
        if not math.isfinite(amount) or amount <= 0:
            raise ValueError
    except ValueError as exc:
        await message.answer(texts.INVALID_AMOUNT_GB)
        return

    source_id = f"{message.chat.id}:{message.message_id}"
    outstanding = db.list_outstanding_manual_traffic(username)
    if outstanding:
        linked = min(amount, sum(float(row["outstanding_gb"]) for row in outstanding))
        lines = [
            texts.GRANT_ALLOCATION_LINE.format(id=row["id"], gb=float(row["outstanding_gb"]))
            for row in outstanding[:12]
        ]
        if len(outstanding) > 12:
            lines.append(texts.MORE_GRANTS.format(count=len(outstanding) - 12))
        await state.update_data(
            grant_amount=amount, grant_source_id=source_id, grant_username=username,
            grant_outstanding=outstanding, grant_owner=outstanding[0]["telegram_id"],
        )
        await state.set_state(GrantTraffic.allocation)
        await _prompt(
            state, message,
            texts.ASK_GRANT_ALLOCATION.format(
                lines="\n".join(lines), amount=amount, linked=linked,
            ),
            reply_markup=keyboards.grant_allocation_kb(),
        )
        return
    await _finish_grant(message, state, bot, username, amount, source_id)


@router.callback_query(F.data.startswith("grant_allocation:"), GrantTraffic.allocation)
async def grant_allocation(call: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    if not await _current_prompt(call, data):
        return
    choice = call.data.split(":", 1)[1]
    if choice not in ("link", "gift"):
        await call.answer(texts.STALE_ACTION, show_alert=True)
        return
    await call.answer()
    await _finish_grant(
        call.message, state, bot, data["grant_username"], data["grant_amount"],
        data["grant_source_id"], allocate_outstanding=choice == "link",
        actor_id=call.from_user.id,
        expected_telegram_id=data["grant_owner"],
        expected_outstanding=data["grant_outstanding"] if choice == "link" else None,
    )


async def _finish_grant(
    message, state, bot, username, amount, source_id, *,
    allocate_outstanding=False, actor_id=None, expected_telegram_id=None,
    expected_outstanding=None,
) -> None:
    try:
        result = db.grant_admin_traffic(
            username=username,
            amount_gb=amount,
            source_type="manual_grant",
            source_id=source_id,
            actor_telegram_id=actor_id or message.from_user.id,
            allocate_outstanding=allocate_outstanding,
            expected_telegram_id=expected_telegram_id,
            expected_outstanding=expected_outstanding,
        )
    except ValueError as exc:
        if "traffic quantity" in str(exc):
            await message.answer(texts.INVALID_AMOUNT_GB)
        else:
            logger.warning("manual traffic grant rejected for %s: %s", username, exc)
            await message.answer(
                texts.GRANT_FAILED.format(error="درخواست تکراری یا نامعتبر است"),
                reply_markup=superadmin_kb(actor_id or message.from_user.id),
            )
        return
    except Exception:
        logger.exception("manual traffic grant failed for %s", username)
        await message.answer(
            texts.GRANT_FAILED.format(error="خطای داخلی"),
            reply_markup=superadmin_kb(actor_id or message.from_user.id),
        )
        return

    await state.clear()
    if result.get("replayed"):
        await message.answer(texts.STALE_ACTION)
        return
    new_gb = bytes_to_gb(result.get("new_traffic_bytes"))
    db.clear_warning_bucket(username)
    await message.answer(
        texts.GRANT_SUCCESS.format(added_gb=amount, username=html.escape(username), new_gb=new_gb),
        reply_markup=superadmin_kb(actor_id or message.from_user.id),
    )
    if result.get("allocations"):
        await message.answer(texts.GRANT_ALLOCATED.format(
            lines="\n".join(
                texts.GRANT_ALLOCATION_LINE.format(id=item["invoice_id"], gb=float(item["gb"]))
                for item in result["allocations"][:12]
            ),
        ))

    target_telegram_id = result.get("telegram_id")
    if target_telegram_id:
        try:
            await bot.send_message(
                target_telegram_id,
                texts.GRANT_NOTIFY_ADMIN.format(
                    username=html.escape(username), added_gb=amount, new_gb=new_gb
                ),
            )
        except Exception:
            pass


@router.message(F.text == texts.BTN_NEW_INVOICE)
async def start_invoice(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.update_data(invoice_creation_key=uuid.uuid4().hex)
    await state.set_state(NewInvoice.target)
    await message.answer(texts.ASK_INVOICE_TARGET, reply_markup=keyboards.cancel_kb())


@router.message(NewInvoice.target, ~F.text.in_(ALL_MENU_TEXTS))
async def invoice_target(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip().translate(_INVOICE_GB_DIGITS)
    if not raw.lstrip("-").isdigit():
        await message.answer(texts.ASK_INVOICE_TARGET)
        return
    await state.update_data(invoice_target=int(raw))
    await state.set_state(NewInvoice.kind)
    await _prompt(state, message, texts.ASK_INVOICE_KIND, reply_markup=keyboards.invoice_kind_kb())


@router.callback_query(F.data.startswith("invoice_kind:"), NewInvoice.kind)
async def invoice_kind(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    if not await _current_prompt(call, data):
        return
    kind = call.data.split(":", 1)[1]
    if kind == "weekly_debt":
        await state.clear()
        await call.answer()
        await call.message.answer(
            texts.INVOICE_DEBT_COLLECTION_GUIDE,
            reply_markup=superadmin_kb(call.from_user.id),
        )
        return
    if kind not in ("delivered_traffic", "nontraffic_service"):
        await call.answer("نوع فاکتور نامعتبر است.", show_alert=True)
        return
    await state.update_data(
        invoice_billing_kind="manual_traffic" if kind == "delivered_traffic" else kind,
        invoice_sold_gb=0.0 if kind == "nontraffic_service" else None,
    )
    await state.set_state(NewInvoice.amount)
    await call.answer()
    await call.message.answer(texts.ASK_INVOICE_AMOUNT, reply_markup=keyboards.cancel_kb())


@router.message(NewInvoice.amount, ~F.text.in_(ALL_MENU_TEXTS))
async def invoice_amount(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip().translate(_INVOICE_GB_DIGITS).replace(",", "").replace("٬", "")
    if not raw.isdigit() or int(raw) <= 0:
        await message.answer(texts.INVALID_WALLET_AMOUNT)
        return
    await state.update_data(invoice_amount=int(raw))
    data = await state.get_data()
    if data.get("invoice_billing_kind") == "manual_traffic":
        await state.set_state(NewInvoice.sold_gb)
        await message.answer(texts.ASK_INVOICE_SOLD_GB, reply_markup=keyboards.cancel_kb())
        return
    await state.set_state(NewInvoice.description)
    await message.answer(texts.ASK_INVOICE_DESCRIPTION, reply_markup=keyboards.cancel_kb())


_INVOICE_GB_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


@router.message(NewInvoice.sold_gb, ~F.text.in_(ALL_MENU_TEXTS))
async def invoice_sold_gb(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip().translate(_INVOICE_GB_DIGITS)
    raw = raw.replace(",", "").replace("٬", "").replace("٫", ".")
    try:
        sold_gb = float(raw)
    except ValueError:
        sold_gb = 0.0
    if not math.isfinite(sold_gb) or sold_gb <= 0:
        await message.answer(texts.ASK_INVOICE_SOLD_GB)
        return
    await state.update_data(invoice_sold_gb=sold_gb)
    await state.set_state(NewInvoice.description)
    await message.answer(texts.ASK_INVOICE_DESCRIPTION, reply_markup=keyboards.cancel_kb())


@router.message(NewInvoice.description, ~F.text.in_(ALL_MENU_TEXTS))
async def invoice_description(message: Message, state: FSMContext) -> None:
    description = (message.text or "").strip()
    if not description:
        await message.answer(texts.ASK_INVOICE_DESCRIPTION)
        return
    await state.update_data(invoice_description=description)
    await state.set_state(NewInvoice.due)
    await _prompt(state, message, texts.ASK_INVOICE_DUE, reply_markup=keyboards.invoice_due_kb())


def _eligible_grants(username):
    # Promotional gifts must never be suggested for a manual sale.
    return [
        row for row in db.list_unreclassified_grants(username)
        if row.get("source_type") in ("manual_grant", "admin_create")
        and float(row["available_gb"]) > 0
    ]


async def _show_grant_picker(state, message, grants, allocations, sold_gb, page=0):
    selected_ids = {a["source_grant_sale_id"] for a in allocations}
    remaining = [g for g in grants if g["id"] not in selected_ids]
    linked = sum(a["gb"] for a in allocations)
    if linked >= sold_gb - 1e-9:
        remaining = []
    page_size = 12
    shown = remaining[page * page_size:(page + 1) * page_size]
    next_page = page + 1 if (page + 1) * page_size < len(remaining) else None
    selected_lines = [
        texts.GRANT_SELECTION_LINE.format(id=a["source_grant_sale_id"], gb=a["gb"])
        for a in allocations
    ]
    prompt = texts.ASK_INVOICE_SELECT_GRANT.format(sold=sold_gb, linked=linked)
    if selected_lines:
        prompt += "\n" + "\n".join(selected_lines)
    await _prompt(
        state, message,
        prompt,
        reply_markup=keyboards.invoice_grant_source_kb(
            shown, next_page=next_page, can_confirm=bool(allocations),
        ),
    )


@router.callback_query(F.data.startswith("invoice_due:"), NewInvoice.due)
async def invoice_due(call: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    if not await _current_prompt(call, data):
        return
    key = call.data.split(":", 1)[1]
    from backend.bot.invoices import DUE_OPTIONS
    if key not in DUE_OPTIONS:
        await call.answer(texts.STALE_ACTION, show_alert=True)
        return
    await call.answer()
    if not data.get("invoice_creation_key"):
        await state.update_data(invoice_creation_key=uuid.uuid4().hex)
    await state.update_data(invoice_due_key=key)
    data = await state.get_data()
    with sessionLocal() as session:
        target_admins = crud.get_admins_by_telegram_id(session, data["invoice_target"])
    if data["invoice_billing_kind"] == "manual_traffic" and not target_admins:
        await state.clear()
        await call.message.answer(texts.INVOICE_PANEL_REQUIRED, reply_markup=superadmin_kb(call.from_user.id))
        return
    if len(target_admins) > 1:
        await state.set_state(NewInvoice.panel)
        await _prompt(
            state, call.message, texts.CHOOSE_PANEL_FOR_INVOICE,
            reply_markup=keyboards.invoice_panel_picker_kb(target_admins),
        )
        return
    await _finish_invoice(call, state, bot, data, key, target_admins[0] if target_admins else None)


@router.callback_query(F.data.startswith("invoice_panel:"), NewInvoice.panel)
async def invoice_panel(call: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    if not await _current_prompt(call, data):
        return
    username = call.data.split(":", 1)[1]
    with sessionLocal() as session:
        selected_admin = crud.get_owned_admin(session, data["invoice_target"], username)
    if not selected_admin:
        await call.answer(texts.STALE_ACTION, show_alert=True)
        return
    await call.answer()
    await _finish_invoice(call, state, bot, data, data["invoice_due_key"], selected_admin)


@router.callback_query(F.data.startswith("invoice_grant:"), NewInvoice.source_grant)
async def invoice_grant_source(call: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    if not await _current_prompt(call, data):
        return
    choice = call.data.split(":", 1)[1]
    with sessionLocal() as session:
        selected_admin = crud.get_owned_admin(session, data["invoice_target"], data["invoice_panel_username"])
    if not selected_admin:
        await call.answer(texts.STALE_ACTION, show_alert=True)
        return
    allocations = data["invoice_allocations"]
    if choice.startswith("page:") or choice.isdigit():
        grants = _eligible_grants(selected_admin.username)
        if choice.startswith("page:"):
            raw_page = choice.split(":", 1)[1]
            if not raw_page.isdigit() or int(raw_page) > len(grants) // 12:
                await call.answer(texts.STALE_ACTION, show_alert=True)
                return
            page = int(raw_page)
        else:
            grant = next((g for g in grants if int(g["id"]) == int(choice)), None)
            remaining = float(data["invoice_sold_gb"]) - sum(a["gb"] for a in allocations)
            if (not grant or remaining <= 1e-9
                    or any(a["source_grant_sale_id"] == int(choice) for a in allocations)):
                await call.answer(texts.STALE_ACTION, show_alert=True)
                return
            allocations = [*allocations, {
                "source_grant_sale_id": int(choice),
                "gb": min(remaining, float(grant["available_gb"])),
            }]
            await state.update_data(invoice_allocations=allocations)
            page = 0
        await call.answer()
        await _show_grant_picker(
            state, call.message, grants, allocations, float(data["invoice_sold_gb"]), page,
        )
        return
    if choice not in ("link", "none") or (choice == "link" and not allocations):
        await call.answer(texts.STALE_ACTION, show_alert=True)
        return
    await call.answer()
    await _finish_invoice(
        call, state, bot, data, data["invoice_due_key"], selected_admin,
        allocations=allocations if choice == "link" else [],
    )


async def _finish_invoice(call, state, bot, data, due_key, selected_admin, *, allocations=None) -> None:
    due_at = due_at_for(due_key)
    target_id = data["invoice_target"]
    billing_kind = data["invoice_billing_kind"]
    if billing_kind == "manual_traffic" and allocations is None:
        if not selected_admin:
            await call.message.answer(texts.INVOICE_PANEL_REQUIRED)
            return
        sold_gb = float(data["invoice_sold_gb"])
        grants = _eligible_grants(selected_admin.username)
        if grants:
            plan = []
            if len(grants) == 1:
                plan = [{"source_grant_sale_id": int(grants[0]["id"]),
                         "gb": min(sold_gb, float(grants[0]["available_gb"]))}]
            await state.update_data(
                invoice_due_key=due_key, invoice_panel_username=selected_admin.username,
                invoice_allocations=plan,
            )
            await state.set_state(NewInvoice.source_grant)
            if len(grants) > 1:
                await _show_grant_picker(state, call.message, grants, plan, sold_gb)
                return
            grant = grants[0]
            line = texts.GRANT_SOURCE_SELECTED_LINE.format(
                id=grant["id"], date=str(grant.get("created_at") or "")[:10] or "—",
                available=float(grant["available_gb"]), take=plan[0]["gb"],
            )
            await _prompt(
                state, call.message,
                texts.ASK_INVOICE_GRANT_SOURCE.format(
                    lines=line, linked=plan[0]["gb"], sold=sold_gb,
                ),
                reply_markup=keyboards.invoice_grant_source_kb(),
            )
            return
        allocations = []
    was_customer = db.has_billing_account(target_id)
    creation_key = data.get("invoice_creation_key")
    if creation_key and creation_key in _recent_invoice_keys:
        await call.message.answer(texts.STALE_ACTION)
        return
    try:
        invoice_id = db.create_invoice(
            telegram_id=target_id, amount=data["invoice_amount"],
            description=data["invoice_description"], due_at=due_at,
            admin_username=selected_admin.username if selected_admin else None,
            sold_gb=float(data.get("invoice_sold_gb") or 0), billing_kind=billing_kind,
            manual_grant_allocations=allocations or [],
            creation_key=creation_key,
        )
    except ValueError:
        logger.warning("manual invoice creation rejected", exc_info=True)
        await call.message.answer(texts.INVOICE_NO_MATCHING_GRANT)
        return
    except Exception:
        logger.exception("manual invoice creation failed")
        await call.message.answer(texts.INVOICE_CREATE_FAILED)
        return
    if creation_key:
        _recent_invoice_keys.append(creation_key)
    await state.clear()
    delivered = True
    try:
        await bot.send_message(
            target_id,
            texts.INVOICE_FOR_CUSTOMER.format(
                id=invoice_id,
                amount=data["invoice_amount"],
                volume_line=(
                    texts.INVOICE_VOLUME_DELIVERED_LINE.format(
                        sold_gb=data["invoice_sold_gb"]
                    )
                    if billing_kind == "manual_traffic"
                    else texts.INVOICE_VOLUME_NONE_LINE
                ),
                description=html.escape(data["invoice_description"]),
                due=describe_due(due_at),
            ),
            reply_markup=keyboards.pay_invoice_kb(invoice_id),
        )
    except Exception:
        delivered = False

    await call.message.answer(
        texts.INVOICE_CREATED.format(
            id=invoice_id,
            telegram_id=target_id,
            amount=data["invoice_amount"],
            kind=(
                texts.INVOICE_KIND_DELIVERED_TRAFFIC
                if billing_kind == "manual_traffic"
                else texts.INVOICE_KIND_NONTRAFFIC
            ),
            sold_gb=(data.get("invoice_sold_gb") or 0),
            due=describe_due(due_at),
        ),
        reply_markup=superadmin_kb(call.from_user.id),
    )
    # Credit purchases are booked as sales the day they happen, so an invoice
    # raised to collect that same debt would count the money a second time.
    debt = db.get_debt(selected_admin.username) if selected_admin else 0
    if debt > 0:
        await call.message.answer(
            texts.INVOICE_PANEL_HAS_DEBT.format(
                username=html.escape(selected_admin.username), debt=debt, id=invoice_id
            )
        )
    if not delivered:
        await call.message.answer(texts.INVOICE_CREATE_NOT_DELIVERED)
    elif not was_customer:
        # A first bill is what opens the wallet and invoices to them, and a reply
        # keyboard only changes when a message arrives carrying the new one.
        try:
            await bot.send_message(
                target_id, texts.ACCOUNT_ACTIVATED, reply_markup=await menu_kb_for(target_id)
            )
        except Exception:
            pass


@router.message(F.text.in_({texts.BTN_INVOICES, texts.BTN_DEBTS}))
async def list_invoices(message: Message) -> None:
    """Everything owed — invoices and weekly credit alike — grouped by customer,
    most urgent first, each with its own warning buttons.

    BTN_DEBTS is only matched so a keyboard still showing the old separate debts
    button lands somewhere sensible.
    """
    customers = bills.by_customer(bills.open_bills())
    if not customers:
        await message.answer(texts.NO_INVOICES)
        return
    await message.answer(bills.render_summary(customers))
    for customer in customers:
        await message.answer(
            bills.render_customer(customer), reply_markup=keyboards.bill_actions_kb(customer)
        )


@router.message(F.text == texts.BTN_SALES_REPORT)
async def show_sales(message: Message) -> None:
    await message.answer(sales.report())


@router.message(F.text == texts.BTN_DIGEST)
async def show_digest(message: Message) -> None:
    await message.answer(await digest.build())


@router.message(F.text == texts.BTN_PANEL_HISTORY)
async def start_panel_history(message: Message, state: FSMContext) -> None:
    await state.set_state(PanelHistory.username)
    await message.answer(texts.ASK_HISTORY_USERNAME, reply_markup=keyboards.cancel_kb())


@router.message(PanelHistory.username, ~F.text.in_(ALL_MENU_TEXTS))
async def finish_panel_history(message: Message, state: FSMContext) -> None:
    await state.clear()
    username = (message.text or "").strip()
    await message.answer(
        sales.history(username), reply_markup=superadmin_kb(message.from_user.id)
    )


@router.callback_query(F.data.startswith("admin_panel_note:"))
async def admin_panel_note_selected(call: CallbackQuery, state: FSMContext) -> None:
    username = call.data.split(":", 1)[1]
    with sessionLocal() as session:
        admin = crud.get_admin_by_username(session, username)
    if not admin:
        await call.answer(texts.NOT_LINKED_RETRY, show_alert=True)
        return
    db.ensure_panel_metadata(admin.telegram_id or 0, [admin.username])
    await state.set_state(PanelNote.value)
    await state.update_data(panel_note_username=admin.username)
    await call.answer()
    await call.message.answer(
        texts.ASK_PANEL_NOTE.format(username=admin.username),
        reply_markup=keyboards.cancel_kb(),
    )


@router.message(PanelNote.value, ~F.text.in_(ALL_MENU_TEXTS))
async def admin_save_panel_note(message: Message, state: FSMContext) -> None:
    note = (message.text or "").strip()
    if len(note) > 160:
        await message.answer(texts.PANEL_NOTE_TOO_LONG, reply_markup=keyboards.cancel_kb())
        return
    username = (await state.get_data()).get("panel_note_username")
    if not username or not db.set_panel_admin_note(username, note):
        await message.answer(texts.NOT_LINKED_RETRY)
        await state.clear()
        return
    await state.clear()
    await message.answer(texts.PANEL_NOTE_SAVED, reply_markup=superadmin_kb(message.from_user.id))


async def _refresh_customer_card(call: CallbackQuery, telegram_id: int) -> None:
    """Redraw the card in place, so it reflects what just happened."""
    refreshed = bills.by_customer(bills.open_bills(telegram_id))
    if not refreshed:
        return
    try:
        await call.message.edit_text(
            bills.render_customer(refreshed[0]),
            reply_markup=keyboards.bill_actions_kb(refreshed[0]),
        )
    except Exception:
        pass


@router.callback_query(F.data.startswith("warnall:"))
async def warn_customer(call: CallbackQuery, bot: Bot) -> None:
    telegram_id = int(call.data.split(":", 1)[1])
    items = sorted(bills.open_bills(telegram_id), key=bills.urgency, reverse=True)
    if not items:
        await call.answer(texts.WARNING_BILL_GONE, show_alert=True)
        return
    try:
        await bot.send_message(
            telegram_id,
            bills.render_warning_for(items),
            reply_markup=keyboards.bill_pay_all_kb(items),
        )
    except Exception:
        await call.answer(texts.WARNING_NOT_DELIVERED, show_alert=True)
        return

    for bill in items:
        bills.mark_warned(bill)
    await call.answer(texts.WARNING_SENT_TOAST)
    await _refresh_customer_card(call, telegram_id)


@router.callback_query(F.data.startswith("delpick:"))
async def pick_bill_to_delete(call: CallbackQuery) -> None:
    telegram_id = int(call.data.split(":", 1)[1])
    items = sorted(bills.open_bills(telegram_id), key=bills.urgency, reverse=True)
    if not items:
        await call.answer(texts.WARNING_BILL_GONE, show_alert=True)
        return
    await call.answer()
    # One debt needs no choosing.
    if len(items) == 1:
        await _ask_delete_confirmation(call, items[0])
        return
    await call.message.answer(
        texts.CHOOSE_INVOICE_TO_DELETE, reply_markup=keyboards.bills_delete_kb(items)
    )


async def _ask_delete_confirmation(call: CallbackQuery, bill) -> None:
    # Writing off money is irreversible, so it takes a second tap.
    await call.message.answer(
        bills.confirm_delete_text(bill), reply_markup=keyboards.confirm_bill_delete_kb(bill)
    )


# Kept for the per-bill buttons on cards sent before this was simplified.
@router.callback_query(F.data.startswith("warn:"))
async def send_nonpayment_warning(call: CallbackQuery, bot: Bot) -> None:
    bill = bills.find(call.data.split(":", 1)[1])
    if bill is None or bill.telegram_id is None:
        await call.answer(texts.WARNING_BILL_GONE, show_alert=True)
        return
    try:
        await bot.send_message(
            bill.telegram_id, bills.render_warning(bill), reply_markup=keyboards.bill_pay_kb(bill)
        )
    except Exception:
        await call.answer(texts.WARNING_NOT_DELIVERED, show_alert=True)
        return

    bills.mark_warned(bill)
    await call.answer(texts.WARNING_SENT_TOAST)
    await _refresh_customer_card(call, bill.telegram_id)


@router.callback_query(F.data.startswith("billdel:"))
async def confirm_bill_delete(call: CallbackQuery) -> None:
    bill = bills.find(call.data.split(":", 1)[1])
    if bill is None:
        await call.answer(texts.WARNING_BILL_GONE, show_alert=True)
        return
    await call.answer()
    await _ask_delete_confirmation(call, bill)


@router.callback_query(F.data.startswith("billdelok:"))
async def do_bill_delete(call: CallbackQuery, bot: Bot) -> None:
    bill = bills.find_confirmation(call.data.split(":", 1)[1])
    if bill is None:
        await call.answer(texts.WARNING_BILL_GONE, show_alert=True)
        return

    written_off = bills.write_off(bill)
    if written_off is None:
        await call.answer(texts.BILL_DELETE_FAILED, show_alert=True)
        return
    done, notice = written_off

    await call.answer()
    await call.message.answer(done, reply_markup=superadmin_kb(call.from_user.id))
    await _notify_customer(call, bot, bill.telegram_id, notice)


@router.callback_query(F.data == "billdel_no")
async def cancel_bill_delete(call: CallbackQuery) -> None:
    await call.answer()
    await call.message.answer(
        texts.DELETE_CANCELLED, reply_markup=superadmin_kb(call.from_user.id)
    )


async def _notify_customer(
    call: CallbackQuery, bot: Bot, telegram_id: int | None, text: str
) -> None:
    if telegram_id is None:
        return
    try:
        await bot.send_message(telegram_id, text)
    except Exception:
        await call.message.answer(texts.BILL_NOTICE_NOT_DELIVERED)


# ---- recording a payment made outside the bot --------------------------------

@router.callback_query(F.data.startswith("paidpick:"))
async def pick_bill_to_mark_paid(call: CallbackQuery) -> None:
    telegram_id = int(call.data.split(":", 1)[1])
    items = sorted(bills.open_bills(telegram_id), key=bills.urgency, reverse=True)
    if not items:
        await call.answer(texts.WARNING_BILL_GONE, show_alert=True)
        return
    await call.answer()
    # One debt needs no choosing.
    if len(items) == 1:
        await _ask_paid_confirmation(call, items[0])
        return
    await call.message.answer(
        texts.CHOOSE_BILL_TO_MARK_PAID, reply_markup=keyboards.bills_mark_paid_kb(items)
    )


async def _ask_paid_confirmation(call: CallbackQuery, bill) -> None:
    # Recording money in is irreversible too, so it takes a second tap.
    if bill.kind == "invoice":
        prompt = texts.CONFIRM_MARK_PAID_INVOICE.format(id=bill.invoice_id, amount=bill.amount)
    else:
        prompt = texts.CONFIRM_MARK_PAID_WEEKLY.format(
            username=bill.username, amount=bill.amount
        )
    await call.message.answer(prompt, reply_markup=keyboards.confirm_bill_paid_kb(bill))


@router.callback_query(F.data.startswith("billpaid:"))
async def confirm_bill_paid(call: CallbackQuery) -> None:
    bill = bills.find(call.data.split(":", 1)[1])
    if bill is None:
        await call.answer(texts.WARNING_BILL_GONE, show_alert=True)
        return
    await call.answer()
    await _ask_paid_confirmation(call, bill)


@router.callback_query(F.data.startswith("billpaidok:"))
async def do_bill_paid(call: CallbackQuery, bot: Bot) -> None:
    bill = bills.find_confirmation(call.data.split(":", 1)[1])
    settled = bills.mark_paid(bill) if bill is not None else None
    if settled is None:
        await call.answer(texts.WARNING_BILL_GONE, show_alert=True)
        return
    done, notice = settled

    await call.answer()
    await call.message.answer(done, reply_markup=superadmin_kb(call.from_user.id))
    await _notify_customer(call, bot, bill.telegram_id, notice)


@router.callback_query(F.data == "billpaid_no")
async def cancel_bill_paid(call: CallbackQuery) -> None:
    await call.answer()
    await call.message.answer(
        texts.MARK_PAID_CANCELLED, reply_markup=superadmin_kb(call.from_user.id)
    )


@router.message(F.text == texts.BTN_TOGGLE_AUTO_APPROVE)
async def toggle_auto_approve(message: Message) -> None:
    turning_on = not auto_approve.is_enabled()
    auto_approve.set_enabled(turning_on)
    await message.answer(
        texts.AUTO_APPROVE_ON if turning_on else texts.AUTO_APPROVE_OFF,
        reply_markup=superadmin_kb(message.from_user.id),
    )


@router.message(F.text == texts.BTN_CREATE_ADMIN)
async def start_create_admin(message: Message, state: FSMContext) -> None:
    await state.set_state(CreateAdmin.username)
    await message.answer(texts.ASK_NEW_ADMIN_USERNAME, reply_markup=keyboards.cancel_kb())


@router.message(CreateAdmin.username, ~F.text.in_(ALL_MENU_TEXTS))
async def create_admin_username(message: Message, state: FSMContext) -> None:
    username = (message.text or "").strip().lower()
    if not username:
        await message.answer(texts.ASK_NEW_ADMIN_USERNAME)
        return
    if not validation.is_valid_username(username):
        await message.answer(texts.USERNAME_INVALID, reply_markup=keyboards.cancel_kb())
        return
    # Check if username is already taken (MIT Panel DB + all Marzban panels)
    try:
        taken = await panel_client.check_username_taken(username)
    except Exception:
        taken = False
    if taken:
        await message.answer(texts.SHOP_USERNAME_TAKEN)
        return
    await state.update_data(new_username=username)
    await state.set_state(CreateAdmin.password)
    await message.answer(texts.ASK_NEW_ADMIN_PASSWORD, reply_markup=keyboards.cancel_kb())


@router.message(CreateAdmin.password, ~F.text.in_(ALL_MENU_TEXTS))
async def create_admin_password(message: Message, state: FSMContext) -> None:
    password = (message.text or "").strip()
    if not password:
        await message.answer(texts.INVALID_PASSWORD)
        return
    if not validation.is_strong_password(password):
        await message.answer(texts.SHOP_PASSWORD_WEAK)
        return
    await state.update_data(new_password=password)

    try:
        panels = await panel_client.list_panels()
    except PanelClientError as exc:
        await state.clear()
        await message.answer(
            texts.CREATE_ADMIN_FAILED.format(error=exc),
            reply_markup=superadmin_kb(message.from_user.id),
        )
        return

    if not panels:
        await state.clear()
        await message.answer(texts.NO_MARZBAN_PANELS, reply_markup=superadmin_kb(message.from_user.id))
        return

    # A single panel needs no choosing; skip straight to the next question.
    if len(panels) == 1:
        await state.update_data(new_panel=panels[0])
        await state.set_state(CreateAdmin.traffic)
        await message.answer(texts.ASK_NEW_ADMIN_TRAFFIC, reply_markup=keyboards.cancel_kb())
        return

    await state.update_data(panel_choices=panels)
    await state.set_state(CreateAdmin.panel)
    await message.answer(
        texts.ASK_NEW_ADMIN_PANEL, reply_markup=keyboards.panel_name_picker_kb(panels)
    )


@router.callback_query(F.data.startswith("newadmin_panel:"), CreateAdmin.panel)
async def create_admin_panel(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    choices = data.get("panel_choices") or []
    index = int(call.data.split(":", 1)[1])
    # A keyboard left over from an earlier, abandoned run would point at a list
    # this state no longer has.
    if index >= len(choices):
        await call.answer(texts.PANEL_CHOICE_EXPIRED, show_alert=True)
        return

    await state.update_data(new_panel=choices[index])
    await state.set_state(CreateAdmin.traffic)
    await call.answer()
    await call.message.answer(texts.ASK_NEW_ADMIN_TRAFFIC, reply_markup=keyboards.cancel_kb())


@router.message(CreateAdmin.panel, ~F.text.in_(ALL_MENU_TEXTS))
async def create_admin_panel_typed(message: Message, state: FSMContext) -> None:
    """Typing instead of tapping would otherwise go unanswered."""
    data = await state.get_data()
    await message.answer(
        texts.ASK_NEW_ADMIN_PANEL,
        reply_markup=keyboards.panel_name_picker_kb(data.get("panel_choices") or []),
    )


@router.message(CreateAdmin.traffic, ~F.text.in_(ALL_MENU_TEXTS))
async def create_admin_traffic(message: Message, state: FSMContext) -> None:
    try:
        traffic = float((message.text or "").strip().replace(",", "."))
        if traffic < 0:
            raise ValueError
    except ValueError:
        await message.answer(texts.INVALID_AMOUNT_GB)
        return
    await state.update_data(new_traffic=traffic)
    await state.set_state(CreateAdmin.expiry)
    await message.answer(texts.ASK_NEW_ADMIN_EXPIRY, reply_markup=keyboards.cancel_kb())


@router.message(CreateAdmin.expiry, ~F.text.in_(ALL_MENU_TEXTS))
async def create_admin_expiry(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if raw == "-":
        expiry = None
    elif raw.isdigit() and int(raw) > 0:
        expiry = int(raw)
    else:
        await message.answer(texts.ASK_NEW_ADMIN_EXPIRY)
        return
    await state.update_data(new_expiry=expiry)
    await state.set_state(CreateAdmin.telegram_id)
    await message.answer(texts.ASK_NEW_ADMIN_TELEGRAM, reply_markup=keyboards.cancel_kb())


def _record_initial_grant(username: str, traffic_gb: float) -> None:
    """Book a new panel's starting volume as a free grant.

    Without this row the volume is invisible to the profit ledger and the
    «صدور فاکتور» flow can't find a grant to turn into a sale. Keyed by the
    admin id, so it is written once per panel.
    """
    try:
        gb = float(traffic_gb or 0)
        if not math.isfinite(gb) or gb <= 0:
            return
        with sessionLocal() as session:
            admin = crud.get_admin_by_username(session, username)
        if admin is None:
            return
        db.record_sale(
            telegram_id=admin.telegram_id, username=admin.username, gb=gb, amount=0,
            method=db.GRANT_METHOD, source_type="admin_create", source_id=admin.id,
            revenue_class="adjustment",
        )
    except Exception:
        logger.exception("could not record the initial grant for new panel %s", username)


@router.message(CreateAdmin.telegram_id, ~F.text.in_(ALL_MENU_TEXTS))
async def create_admin_finish(message: Message, state: FSMContext, bot: Bot) -> None:
    raw = (message.text or "").strip()
    if raw == "-":
        target_id = None
    elif raw.lstrip("-").isdigit():
        target_id = int(raw)
    else:
        await message.answer(texts.ASK_NEW_ADMIN_TELEGRAM)
        return

    data = await state.get_data()
    await state.clear()
    await message.answer(texts.CREATING_ADMIN)

    try:
        result = await panel_client.create_admin(
            username=data["new_username"],
            password=data["new_password"],
            panel=data["new_panel"],
            traffic_gb=data["new_traffic"],
            expiry_days=data["new_expiry"],
            telegram_id=target_id,
        )
    except PanelClientError as exc:
        await message.answer(
            texts.CREATE_ADMIN_FAILED.format(error=exc),
            reply_markup=superadmin_kb(message.from_user.id),
        )
        return

    _record_initial_grant(data["new_username"], data["new_traffic"])

    expiry = result.get("expiry_date")
    panel_url = settings.panel_link_url
    success_text = texts.CREATE_ADMIN_SUCCESS.format(
        url=panel_url,
        username=data["new_username"],
        password=data["new_password"],
        traffic_gb=data["new_traffic"],
        expiry=expiry[:10] if expiry else "بدون انقضا",
    )
    await message.answer(
        success_text,
        reply_markup=keyboards.panel_login_kb(),
    )

    await message.answer(texts.PANEL_MENU_PROMPT, reply_markup=superadmin_kb(message.from_user.id))

    if target_id:
        db.ensure_user(target_id)
        db.set_user_linked(target_id, True)
        try:
            await bot.send_message(target_id, success_text, reply_markup=keyboards.panel_login_kb())
        except Exception:
            pass

    # Offer the bot while they are still here. It is a separate step on
    # purpose: the panel is useful on its own, and the bot needs a token and a
    # domain that only the superadmin can supply.
    if mitseller.provision_configured():
        created = None
        with sessionLocal() as session:
            created = crud.get_admin_by_username(session, data["new_username"])
        if created is not None:
            await message.answer(
                texts.ASK_WANT_BOT.format(username=created.username),
                reply_markup=keyboards.bot_ask_kb("bot_make", created.id),
            )


@router.message(F.text == texts.BTN_TOGGLE_DELAYED)
async def start_toggle_delayed(message: Message, state: FSMContext) -> None:
    await state.update_data(payment_mode="delayed")
    await state.set_state(TogglePaymentMode.username)
    enabled = db.list_delayed_enabled()
    current = ("\n\nفعال‌ها: " + "، ".join(enabled)) if enabled else ""
    await message.answer(texts.ASK_PAYMENT_MODE_USERNAME + current, reply_markup=keyboards.cancel_kb())


@router.message(F.text == texts.BTN_TOGGLE_CONSUMPTION)
async def start_toggle_consumption(message: Message, state: FSMContext) -> None:
    await state.update_data(payment_mode="consumption")
    await state.set_state(TogglePaymentMode.username)
    enabled = db.list_consumption_enabled()
    current = ("\n\nفعال‌ها: " + "، ".join(enabled)) if enabled else ""
    await message.answer(texts.ASK_PAYMENT_MODE_USERNAME + current, reply_markup=keyboards.cancel_kb())


@router.message(TogglePaymentMode.username, ~F.text.in_(ALL_MENU_TEXTS))
async def finish_toggle_payment_mode(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    await state.clear()
    username = (message.text or "").strip()
    mode = data.get("payment_mode", "delayed")
    if not username:
        await message.answer(texts.ASK_PAYMENT_MODE_USERNAME, reply_markup=superadmin_kb(message.from_user.id))
        return

    current_mode = db.get_weekly_mode(username)

    if current_mode != mode and metering.is_metered_username(username):
        # Billed for real usage already; a second billing model would charge twice.
        await message.answer(
            texts.METERED_NO_OTHER_MODE.format(username=username),
            reply_markup=superadmin_kb(message.from_user.id),
        )
        return

    if current_mode != mode and reseller.is_member(username):
        # A reseller's member is billed through that reseller, never on credit.
        await message.answer(
            texts.RS_MEMBER_NO_CREDIT.format(username=html.escape(username)),
            reply_markup=superadmin_kb(message.from_user.id),
        )
        return

    if current_mode == mode:
        # Already in this mode -> disable
        db.set_weekly_enabled(username, False)
        if mode == "delayed":
            template = texts.DELAYED_ENABLED_OFF
        else:
            template = texts.CONSUMPTION_ENABLED_OFF
    else:
        # Enable this mode (switches from disabled or from the other mode)
        db.set_weekly_mode(username, mode)
        if mode == "delayed":
            template = texts.DELAYED_ENABLED_ON
        else:
            template = texts.CONSUMPTION_ENABLED_ON

    await message.answer(
        template.format(username=username), reply_markup=superadmin_kb(message.from_user.id)
    )


@router.message(F.text == texts.BTN_GRANT_WALLET)
async def start_grant_wallet(message: Message, state: FSMContext) -> None:
    await state.set_state(GrantWallet.telegram_id)
    await message.answer(texts.ASK_GRANT_WALLET_ID, reply_markup=keyboards.cancel_kb())


@router.message(GrantWallet.telegram_id, ~F.text.in_(ALL_MENU_TEXTS))
async def get_grant_wallet_id(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.lstrip("-").isdigit():
        await message.answer(texts.INVALID_WALLET_AMOUNT)
        return
    await state.update_data(target_telegram_id=int(raw))
    await state.set_state(GrantWallet.amount)
    await message.answer(texts.ASK_GRANT_WALLET_AMOUNT, reply_markup=keyboards.cancel_kb())


@router.message(GrantWallet.amount, ~F.text.in_(ALL_MENU_TEXTS))
async def finish_grant_wallet(message: Message, state: FSMContext, bot: Bot) -> None:
    raw = (message.text or "").strip().replace(",", "")
    if not raw.isdigit() or int(raw) <= 0:
        await message.answer(texts.INVALID_WALLET_AMOUNT)
        return

    data = await state.get_data()
    await state.clear()
    target_id, amount = data["target_telegram_id"], int(raw)

    try:
        result = db.grant_wallet_balance(
            target_id,
            amount,
            source_type="manual_wallet_adjustment",
            source_id=f"{message.chat.id}:{message.message_id}",
            actor_telegram_id=message.from_user.id,
        )
    except Exception:
        logger.exception("manual wallet credit failed for target %s", target_id)
        await message.answer(
            "⚠️ افزایش اعتبار کیف پول ثبت نشد. لطفاً وضعیت را بررسی کنید.",
            reply_markup=superadmin_kb(message.from_user.id),
        )
        return

    if not result.get("replayed"):
        apply_wallet_to_debts(target_id)
    balance = result["wallet_balance"]

    await message.answer(
        texts.GRANT_WALLET_SUCCESS.format(
            telegram_id=target_id, amount=amount, balance=balance
        ),
        reply_markup=superadmin_kb(message.from_user.id),
    )
    if not result.get("replayed"):
        try:
            await bot.send_message(
                target_id, texts.WALLET_CHARGED_ADMIN.format(amount=amount, balance=balance)
            )
        except Exception:
            logger.info("could not notify user %s about admin wallet adjustment", target_id)


@router.message(F.text == texts.BTN_SYNC_TELEGRAM_IDS)
async def sync_telegram_ids(message: Message) -> None:
    await message.answer(texts.SYNC_RUNNING)
    try:
        result = await panel_client.sync_telegram_ids()
    except PanelClientError as exc:
        await message.answer(
            texts.SYNC_FAILED.format(error=exc), reply_markup=superadmin_kb(message.from_user.id)
        )
        return

    updated = result.get("updated") or []
    if not updated:
        await message.answer(texts.SYNC_RESULT_NONE, reply_markup=superadmin_kb(message.from_user.id))
        return

    text = texts.SYNC_RESULT_HEADER.format(count=len(updated))
    for a in updated:
        text += texts.SYNC_RESULT_LINE.format(username=a["username"], telegram_id=a["telegram_id"])
    await message.answer(text, reply_markup=superadmin_kb(message.from_user.id))


# ---- add panel via bot --------------------------------------------------------

@router.message(F.text == texts.BTN_ADD_PANEL)
async def start_create_panel(message: Message, state: FSMContext) -> None:
    await state.set_state(CreatePanel.name)
    await message.answer(texts.ASK_PANEL_NAME, reply_markup=keyboards.cancel_kb())


@router.message(CreatePanel.name, ~F.text.in_(ALL_MENU_TEXTS))
async def create_panel_name(message: Message, state: FSMContext) -> None:
    name = (message.text or "").strip()
    if not name:
        await message.answer(texts.ASK_PANEL_NAME)
        return
    await state.update_data(panel_name=name)
    await state.set_state(CreatePanel.url)
    await message.answer(texts.ASK_PANEL_URL, reply_markup=keyboards.cancel_kb())


@router.message(CreatePanel.url, ~F.text.in_(ALL_MENU_TEXTS))
async def create_panel_url(message: Message, state: FSMContext) -> None:
    url = (message.text or "").strip()
    if not url:
        await message.answer(texts.ASK_PANEL_URL)
        return
    await state.update_data(panel_url=url)
    await state.set_state(CreatePanel.username)
    await message.answer(texts.ASK_PANEL_ADMIN_USER, reply_markup=keyboards.cancel_kb())


@router.message(CreatePanel.username, ~F.text.in_(ALL_MENU_TEXTS))
async def create_panel_username(message: Message, state: FSMContext) -> None:
    username = (message.text or "").strip()
    if not username:
        await message.answer(texts.ASK_PANEL_ADMIN_USER)
        return
    if validation.has_space(username):
        await message.answer(texts.USERNAME_NO_SPACE, reply_markup=keyboards.cancel_kb())
        return
    await state.update_data(panel_admin_user=username)
    await state.set_state(CreatePanel.password)
    await message.answer(texts.ASK_PANEL_ADMIN_PASS, reply_markup=keyboards.cancel_kb())


@router.message(CreatePanel.password, ~F.text.in_(ALL_MENU_TEXTS))
async def create_panel_finish(message: Message, state: FSMContext) -> None:
    password = (message.text or "").strip()
    if not password:
        await message.answer(texts.ASK_PANEL_ADMIN_PASS)
        return
    data = await state.get_data()
    await state.clear()
    await message.answer(texts.CREATING_PANEL)

    try:
        result = await panel_client.create_panel(
            name=data["panel_name"],
            url=data["panel_url"],
            username=data["panel_admin_user"],
            password=password,
        )
    except PanelClientError as exc:
        await message.answer(
            texts.PANEL_CREATED_FAIL.format(error=exc),
            reply_markup=superadmin_kb(message.from_user.id),
        )
        return

    await message.answer(
        texts.PANEL_CREATED_OK.format(name=result["name"]),
        reply_markup=superadmin_kb(message.from_user.id),
    )


# ---- per-admin pricing -------------------------------------------------------

@router.message(F.text == texts.BTN_SET_ADMIN_PRICE)
async def start_set_admin_price(message: Message, state: FSMContext) -> None:
    await state.set_state(SetAdminPrice.admin_username)
    await message.answer(texts.ASK_ADMIN_FOR_PRICE, reply_markup=keyboards.cancel_kb())


@router.message(SetAdminPrice.admin_username, ~F.text.in_(ALL_MENU_TEXTS))
async def get_admin_price_username(message: Message, state: FSMContext) -> None:
    username = (message.text or "").strip()
    if not username:
        await message.answer(texts.ASK_ADMIN_FOR_PRICE)
        return
    # Verify admin exists via panel's ORM
    with sessionLocal() as session:
        admin_obj = crud.get_admin_by_username(session, username)
    if not admin_obj:
        await state.clear()
        await message.answer(
            texts.ADMIN_NOT_FOUND.format(admin=username),
            reply_markup=superadmin_kb(message.from_user.id),
        )
        return
    current = db.get_admin_price(username)
    current_text = f"\nقیمت فعلی: {current:,} تومان" if current is not None else ""
    await state.update_data(admin_price_target=username)
    await state.set_state(SetAdminPrice.price)
    await message.answer(
        texts.ASK_ADMIN_PRICE_VALUE.format(admin=username) + current_text,
        reply_markup=keyboards.cancel_kb(),
    )


@router.message(SetAdminPrice.price, ~F.text.in_(ALL_MENU_TEXTS))
async def finish_set_admin_price(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip().replace(",", "")
    try:
        price = float(raw)
        if price < 0:
            raise ValueError
    except ValueError:
        await message.answer(texts.INVALID_PRICE, reply_markup=superadmin_kb(message.from_user.id))
        return
    data = await state.get_data()
    await state.clear()
    admin = data["admin_price_target"]
    if price == 0:
        db.remove_admin_price(admin)
        await message.answer(
            texts.ADMIN_PRICE_CLEARED.format(admin=admin),
            reply_markup=superadmin_kb(message.from_user.id),
        )
    else:
        db.set_admin_price(admin, price)
        await message.answer(
            texts.ADMIN_PRICE_SET.format(admin=admin, price=int(price)),
            reply_markup=superadmin_kb(message.from_user.id),
        )


@router.message(F.text == texts.BTN_LIST_ADMIN_PRICE)
async def list_admin_prices(message: Message) -> None:
    with db._connect() as conn:
        rows = conn.execute(
            "SELECT admin_username, price_per_gb FROM admin_prices ORDER BY admin_username"
        ).fetchall()
    if not rows:
        await message.answer(texts.ADMIN_PRICES_NONE, reply_markup=superadmin_kb(message.from_user.id))
        return
    lines = [texts.ADMIN_PRICE_LINE.format(admin=r["admin_username"], price=int(r["price_per_gb"])) for r in rows]
    await message.answer(
        texts.ADMIN_PRICES_LIST.format(lines="\n".join(lines)),
        reply_markup=superadmin_kb(message.from_user.id),
    )


@router.message(F.text == texts.BTN_CLEAR_ADMIN_PRICE)
async def start_clear_admin_price(message: Message, state: FSMContext) -> None:
    await state.set_state(ClearAdminPrice.admin_username)
    await message.answer(texts.ASK_ADMIN_FOR_PRICE, reply_markup=keyboards.cancel_kb())


@router.message(ClearAdminPrice.admin_username, ~F.text.in_(ALL_MENU_TEXTS))
async def finish_clear_admin_price(message: Message, state: FSMContext) -> None:
    username = (message.text or "").strip()
    if not username:
        await message.answer(texts.ASK_ADMIN_FOR_PRICE)
        return
    current = db.get_admin_price(username)
    if current is None:
        await state.clear()
        await message.answer(
            texts.ADMIN_NOT_FOUND.format(admin=username),
            reply_markup=superadmin_kb(message.from_user.id),
        )
        return
    db.remove_admin_price(username)
    await state.clear()
    await message.answer(
        texts.ADMIN_PRICE_CLEARED.format(admin=username),
        reply_markup=superadmin_kb(message.from_user.id),
    )


# ---------------------------------------------------------------------------
# Observer sub-admins: exempt from every automatic billing path
# ---------------------------------------------------------------------------

@router.message(F.text == texts.BTN_MARK_OBSERVER)
async def start_mark_observer(message: Message, state: FSMContext) -> None:
    await state.set_state(MarkObserver.admin_username)
    await message.answer(texts.ASK_OBSERVER_USERNAME, reply_markup=keyboards.cancel_kb())


@router.message(MarkObserver.admin_username, ~F.text.in_(ALL_MENU_TEXTS))
async def finish_mark_observer(message: Message, state: FSMContext, bot: Bot) -> None:
    username = (message.text or "").strip()
    if not username:
        await message.answer(texts.ASK_OBSERVER_USERNAME)
        return
    with sessionLocal() as session:
        admin_obj = crud.get_admin_by_username(session, username)
    if not admin_obj:
        await state.clear()
        await message.answer(
            texts.ADMIN_NOT_FOUND.format(admin=username),
            reply_markup=superadmin_kb(message.from_user.id),
        )
        return
    result = db.mark_observer_admin(
        username,
        marked_by=message.from_user.id,
        telegram_id=admin_obj.telegram_id,
    )
    if result["added"]:
        # Observers are exempt from automatic billing, so any lock this admin
        # was under must not outlive the mark.
        try:
            await access_lock.force_release_if_locked(bot, username)
        except Exception:
            pass
    await state.clear()
    if not result["added"]:
        await message.answer(
            texts.OBSERVER_ALREADY_MARKED.format(admin=username),
            reply_markup=superadmin_kb(message.from_user.id),
        )
        return
    lines = [texts.OBSERVER_MARKED.format(admin=username)]
    if result["invoices_cancelled"]:
        lines.append(texts.OBSERVER_CLEAN_INVOICES.format(count=result["invoices_cancelled"]))
    if result["debt_cleared"]:
        lines.append(texts.OBSERVER_CLEAN_DEBT.format(amount=result["debt_cleared"]))
    await message.answer(
        "\n".join(lines),
        reply_markup=superadmin_kb(message.from_user.id),
    )


@router.message(F.text == texts.BTN_UNMARK_OBSERVER)
async def start_unmark_observer(message: Message, state: FSMContext) -> None:
    await state.set_state(UnmarkObserver.admin_username)
    await message.answer(texts.ASK_OBSERVER_USERNAME, reply_markup=keyboards.cancel_kb())


@router.message(UnmarkObserver.admin_username, ~F.text.in_(ALL_MENU_TEXTS))
async def finish_unmark_observer(message: Message, state: FSMContext) -> None:
    # No existence check: the panel row may already be deleted while the
    # observer entry still needs cleaning up.
    username = (message.text or "").strip()
    if not username:
        await message.answer(texts.ASK_OBSERVER_USERNAME)
        return
    removed = db.unmark_observer_admin(username)
    await state.clear()
    await message.answer(
        texts.OBSERVER_UNMARKED.format(admin=username)
        if removed
        else texts.OBSERVER_NOT_MARKED.format(admin=username),
        reply_markup=superadmin_kb(message.from_user.id),
    )


@router.message(F.text == texts.BTN_LIST_OBSERVERS)
async def list_observers(message: Message) -> None:
    observers = db.list_observer_admins()
    if not observers:
        await message.answer(
            texts.OBSERVERS_NONE,
            reply_markup=superadmin_kb(message.from_user.id),
        )
        return
    lines = [texts.OBSERVER_LINE.format(admin=name) for name in observers]
    await message.answer(
        texts.OBSERVERS_LIST.format(lines="\n".join(lines)),
        reply_markup=superadmin_kb(message.from_user.id),
    )


@router.message(F.text == texts.BTN_UNLOCK_ADMIN)
async def start_unlock_admin(message: Message, state: FSMContext) -> None:
    await state.set_state(UnlockAdmin.admin_username)
    await message.answer(texts.ASK_UNLOCK_ADMIN, reply_markup=keyboards.cancel_kb())


@router.message(UnlockAdmin.admin_username, ~F.text.in_(ALL_MENU_TEXTS))
async def finish_unlock_admin(message: Message, state: FSMContext, bot: Bot) -> None:
    username = (message.text or "").strip()
    if not username:
        await message.answer(texts.ASK_UNLOCK_ADMIN)
        return
    with sessionLocal() as session:
        admin_obj = crud.get_admin_by_username(session, username)
    if not admin_obj:
        await state.clear()
        await message.answer(
            texts.ADMIN_NOT_FOUND.format(admin=username),
            reply_markup=superadmin_kb(message.from_user.id),
        )
        return
    status = await access_lock.manual_unlock(bot, username)
    await state.clear()
    text = {
        "unlocked": texts.UNLOCK_ADMIN_DONE.format(username=username),
        "no_lock": texts.UNLOCK_ADMIN_NONE.format(username=username),
        "unknown": texts.ADMIN_NOT_FOUND.format(admin=username),
    }.get(status, texts.UNLOCK_ADMIN_FAILED)
    await message.answer(
        text, reply_markup=superadmin_kb(message.from_user.id)
    )


# ---------------------------------------------------------------------------
# Referral code management
# ---------------------------------------------------------------------------

@router.message(F.text == texts.BTN_MANAGE_REFERRALS)
async def start_manage_referrals(message: Message) -> None:
    codes = db.list_referral_codes()
    if not codes:
        await message.answer(
            texts.REFERRAL_CODES_NONE,
            reply_markup=superadmin_kb(message.from_user.id),
        )
        return
    lines = [
        texts.REFERRAL_CODE_LINE.format(
            code=c["code"],
            owner=c["owner_telegram_id"],
            bonus=c["bonus_percent"],
            price=int(c["price_per_gb"]),
            status="فعال" if c["enabled"] else "غیرفعال",
        )
        for c in codes
    ]
    await message.answer(
        texts.REFERRAL_CODES_HEADER + "\n".join(lines),
        reply_markup=superadmin_kb(message.from_user.id),
    )


@router.message(F.text == texts.BTN_ADD_REFERRAL_CODE)
async def start_add_referral(message: Message, state: FSMContext) -> None:
    await state.set_state(ReferralManage.owner)
    await message.answer(texts.REFERRAL_ASK_OWNER, reply_markup=keyboards.cancel_kb())


@router.message(ReferralManage.owner, ~F.text.in_(ALL_MENU_TEXTS))
async def get_referral_owner(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.lstrip("-").isdigit():
        await message.answer(texts.REFERRAL_ASK_OWNER)
        return
    await state.update_data(ref_owner=int(raw))
    await state.set_state(ReferralManage.code)
    await message.answer(texts.REFERRAL_ASK_CODE_STR, reply_markup=keyboards.cancel_kb())


@router.message(ReferralManage.code, ~F.text.in_(ALL_MENU_TEXTS))
async def get_referral_code_str(message: Message, state: FSMContext) -> None:
    code = (message.text or "").strip()
    if not code:
        await message.answer(texts.REFERRAL_ASK_CODE_STR)
        return
    await state.update_data(ref_code=code)
    await state.set_state(ReferralManage.bonus)
    await message.answer(texts.REFERRAL_ASK_BONUS, reply_markup=keyboards.cancel_kb())


@router.message(ReferralManage.bonus, ~F.text.in_(ALL_MENU_TEXTS))
async def get_referral_bonus(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip().replace("%", "")
    try:
        bonus = float(raw)
        if bonus <= 0 or bonus > 100:
            raise ValueError
    except ValueError:
        await message.answer(texts.REFERRAL_ASK_BONUS)
        return
    await state.update_data(ref_bonus=bonus)
    await state.set_state(ReferralManage.price)
    await message.answer(texts.REFERRAL_ASK_PRICE, reply_markup=keyboards.cancel_kb())


@router.message(ReferralManage.price, ~F.text.in_(ALL_MENU_TEXTS))
async def get_referral_price(message: Message, state: FSMContext, bot: Bot) -> None:
    raw = (message.text or "").strip().replace(",", "")
    try:
        price = float(raw)
        if price <= 0:
            raise ValueError
    except ValueError:
        await message.answer(texts.REFERRAL_ASK_PRICE)
        return

    data = await state.get_data()
    await state.clear()

    db.create_referral_code(
        telegram_id=data["ref_owner"],
        code=data["ref_code"],
        bonus_percent=data["ref_bonus"],
        price_per_gb=price,
    )
    await message.answer(
        texts.REFERRAL_CREATED,
        reply_markup=superadmin_kb(message.from_user.id),
    )

    # Notify the referral owner about their new code
    owner_tid = data["ref_owner"]
    try:
        await bot.send_message(
            owner_tid,
            texts.REFERRAL_REQUEST_APPROVED_NOTIFY.format(
                code=data["ref_code"],
                bonus=int(data["ref_bonus"]),
                price=int(price),
            ),
        )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Delete admin (panel)
# ---------------------------------------------------------------------------

@router.message(F.text == texts.BTN_DELETE_ADMIN)
async def start_delete_admin(message: Message, state: FSMContext) -> None:
    await state.set_state(DeleteAdmin.username)
    await message.answer(texts.DELETE_ADMIN_ASK, reply_markup=keyboards.cancel_kb())


@router.message(DeleteAdmin.username, ~F.text.in_(ALL_MENU_TEXTS))
async def confirm_delete_admin(message: Message, state: FSMContext) -> None:
    username = (message.text or "").strip()
    if not username:
        await message.answer(texts.DELETE_ADMIN_ASK)
        return
    with sessionLocal() as session:
        admin_obj = crud.get_admin_by_username(session, username)
    if not admin_obj:
        await state.clear()
        await message.answer(
            texts.ADMIN_NOT_FOUND.format(admin=username),
            reply_markup=superadmin_kb(message.from_user.id),
        )
        return
    await state.update_data(delete_admin_target=username)
    await message.answer(
        texts.DELETE_ADMIN_CONFIRM.format(username=username),
        reply_markup=keyboards.delete_admin_confirm_kb(username),
    )


@router.callback_query(F.data.startswith("del_admin_yes:"))
async def finish_delete_admin(call: CallbackQuery, state: FSMContext) -> None:
    username = call.data.split(":", 1)[1]
    await state.clear()
    await call.answer()

    try:
        from backend.bot import panel_client
        result = await panel_client.delete_admin_by_username(username)
    except Exception as exc:
        await call.message.answer(
            texts.DELETE_ADMIN_FAILED.format(error=exc),
            reply_markup=superadmin_kb(call.from_user.id),
        )
        return

    # Notify superadmin
    await call.message.answer(
        texts.DELETE_ADMIN_SUCCESS_SUPERADMIN.format(username=username),
        reply_markup=superadmin_kb(call.from_user.id),
    )

    # Notify owner if they have a telegram_id — simple message, no Marzban note
    telegram_id = result.get("telegram_id")
    if telegram_id:
        try:
            await call.bot.send_message(
                telegram_id,
                texts.DELETE_ADMIN_SUCCESS_OWNER.format(username=username),
            )
        except Exception:
            pass


@router.callback_query(F.data == "del_admin_no")
async def cancel_delete_admin(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.answer("لغو شد")
    await call.message.answer(
        texts.CANCELLED,
        reply_markup=superadmin_kb(call.from_user.id),
    )


@router.callback_query(F.data.regexp(r"^(invoice_kind|invoice_due|invoice_panel|invoice_grant|grant_allocation):"))
async def stale_invoice_action(call: CallbackQuery) -> None:
    await call.answer(texts.STALE_ACTION, show_alert=True)
