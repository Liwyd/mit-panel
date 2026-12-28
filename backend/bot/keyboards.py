from aiogram.types import CopyTextButton, InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder

from backend.bot import black_friday, texts


def main_menu_kb(user_id: int | None = None) -> ReplyKeyboardMarkup:
    kb = ReplyKeyboardBuilder()
    # While the event runs the red button sits alone on a first row; the rest of
    # the layout below is exactly what it is the rest of the year. A reseller's
    # member (known when `user_id` is passed) is never shown the superadmin's event.
    bf_active = black_friday.is_active_for(user_id)
    if bf_active:
        kb.row(KeyboardButton(text=texts.BTN_BLACK_FRIDAY, style="danger"))
    kb.button(text=texts.BTN_TOPUP)
    kb.button(text=texts.BTN_MY_PANELS)
    kb.button(text=texts.BTN_WALLET)
    kb.button(text=texts.BTN_CHANGE_PASSWORD)
    kb.button(text=texts.BTN_TUTORIALS)
    kb.button(text=texts.BTN_FORECAST)
    kb.button(text=texts.BTN_MY_INVOICES)
    kb.button(text=texts.BTN_CREATE_PANEL)
    kb.button(text=texts.BTN_REQUEST_BOT)
    kb.button(text=texts.BTN_REQUEST_REFERRAL)
    kb.button(text=texts.BTN_PANEL_PREVIEW)
    kb.button(text=texts.BTN_SUPPORT)
    if bf_active:
        kb.adjust(1, 2, 2, 2, 2, 2, 1)
    else:
        kb.adjust(2, 2, 2, 2, 2, 1)
    return kb.as_markup(resize_keyboard=True)


def unlinked_menu_kb(user_id: int | None = None) -> ReplyKeyboardMarkup:
    """Someone with no panel yet still has an account with us: they can hold a
    balance and be invoiced, so the money side of the bot is open to them. The
    panel button is where activation and the requests live."""
    kb = ReplyKeyboardBuilder()
    bf_active = black_friday.is_active_for(user_id)
    if bf_active:
        kb.row(KeyboardButton(text=texts.BTN_BLACK_FRIDAY, style="danger"))
    kb.button(text=texts.BTN_WALLET)
    kb.button(text=texts.BTN_MY_INVOICES)
    kb.button(text=texts.BTN_MY_PANELS)
    kb.button(text=texts.BTN_REQUEST_REFERRAL)
    kb.button(text=texts.BTN_PANEL_PREVIEW)
    kb.button(text=texts.BTN_SUPPORT)
    if bf_active:
        kb.adjust(1, 2, 2, 2)
    else:
        kb.adjust(2, 2, 2)
    return kb.as_markup(resize_keyboard=True)


def prospect_menu_kb(user_id: int | None = None) -> ReplyKeyboardMarkup:
    """Shown to users who have no panel yet — shop-style."""
    kb = ReplyKeyboardBuilder()
    bf_active = black_friday.is_active_for(user_id)
    if bf_active:
        kb.row(KeyboardButton(text=texts.BTN_BLACK_FRIDAY, style="danger"))
    kb.button(text=texts.BTN_REQUEST_PANEL)
    kb.button(text=texts.BTN_MY_PANELS)
    kb.button(text=texts.BTN_REQUEST_REFERRAL)
    kb.button(text=texts.BTN_PANEL_PREVIEW)
    kb.button(text=texts.BTN_SUPPORT)
    if bf_active:
        kb.adjust(1, 2, 2, 1)
    else:
        kb.adjust(2, 2, 1)
    return kb.as_markup(resize_keyboard=True)


def panel_request_kb() -> ReplyKeyboardMarkup:
    """The activation screen: the way in is the shop, plus a way back."""
    kb = ReplyKeyboardBuilder()
    kb.button(text=texts.BTN_REQUEST_PANEL)
    kb.button(text=texts.BTN_BACK)
    kb.adjust(1, 1)
    return kb.as_markup(resize_keyboard=True)


def _reply_kb(*labels, layout=(2,)) -> ReplyKeyboardMarkup:
    kb = ReplyKeyboardBuilder()
    for label in labels:
        kb.button(text=label)
    kb.adjust(*layout)
    return kb.as_markup(resize_keyboard=True)


def superadmin_menu_kb() -> ReplyKeyboardMarkup:
    """Root menu: sections, not the whole feature list.

    Twenty-odd buttons on one keyboard filled the screen and buried the one
    thing that is actually time-critical — the pending requests — so everything
    else moves a tap away, grouped by what it is for.
    """
    return _reply_kb(
        texts.BTN_PENDING_REQUESTS,
        texts.BTN_PENDING_REFERRAL_REQUESTS,
        texts.BTN_SEC_PANELS,
        texts.BTN_SEC_FINANCE,
        texts.BTN_SEC_USERS,
        texts.BTN_TUTORIALS,
        texts.BTN_SEC_SETTINGS,
        layout=(2, 2, 2, 1),
    )


def panels_section_kb() -> ReplyKeyboardMarkup:
    return _reply_kb(
        texts.BTN_ALL_PANELS,
        texts.BTN_CREATE_ADMIN,
        texts.BTN_CREATE_BOT_FOR_ADMIN,
        texts.BTN_BOT_REQUESTS,
        texts.BTN_DELETE_BOT,
        texts.BTN_METERED_ADMIN,
        texts.BTN_ADD_PANEL,
        texts.BTN_GRANT_TRAFFIC,
        texts.BTN_PANEL_HISTORY,
        texts.BTN_SYNC_TELEGRAM_IDS,
        texts.BTN_DELETE_ADMIN,
        texts.BTN_DELETE_TUTORIAL,
        texts.BTN_BACK,
        layout=(2, 2, 2, 2, 2, 2, 1),
    )


def finance_section_kb() -> ReplyKeyboardMarkup:
    return _reply_kb(
        texts.BTN_BOT_MAINTENANCE,
        texts.BTN_INVOICES,
        texts.BTN_NEW_INVOICE,
        texts.BTN_SALES_REPORT,
        texts.BTN_DIGEST,
        texts.BTN_GRANT_WALLET,
        texts.BTN_TOGGLE_DELAYED,
        texts.BTN_TOGGLE_CONSUMPTION,
        texts.BTN_BF_STATS,
        texts.BTN_SUSPEND_ADMIN,
        texts.BTN_UNSUSPEND_ADMIN,
        texts.BTN_BACK,
        layout=(2, 2, 2, 2, 1, 2, 1),
    )


def users_section_kb() -> ReplyKeyboardMarkup:
    return _reply_kb(
        texts.BTN_SEARCH_USER,
        texts.BTN_BROADCAST,
        texts.BTN_GRANT_RESELLER,
        texts.BTN_RESELLERS,
        texts.BTN_BACK,
        layout=(2, 2, 1),
    )


def tutorials_section_kb() -> ReplyKeyboardMarkup:
    return _reply_kb(
        texts.BTN_VIEW_TUTORIALS,
        texts.BTN_ADD_TUTORIAL,
        texts.BTN_DELETE_TUTORIAL,
        texts.BTN_BACK,
        layout=(1, 2, 1),
    )


def settings_section_kb() -> ReplyKeyboardMarkup:
    return _reply_kb(
        texts.BTN_TOGGLE_AUTO_APPROVE,
        texts.BTN_SET_PRICE,
        texts.BTN_SET_CARD,
        texts.BTN_SET_ADMIN_PRICE,
        texts.BTN_LIST_ADMIN_PRICE,
        texts.BTN_CLEAR_ADMIN_PRICE,
        texts.BTN_MARK_OBSERVER,
        texts.BTN_UNMARK_OBSERVER,
        texts.BTN_LIST_OBSERVERS,
        texts.BTN_UNLOCK_ADMIN,
        texts.BTN_TOGGLE_FORCE_JOIN,
        texts.BTN_SET_FORCE_JOIN_CHANNEL,
        texts.BTN_TOGGLE_CHANNEL_REMINDER,
        texts.BTN_ADD_REFERRAL_CODE,
        texts.BTN_MANAGE_REFERRALS,
        texts.BTN_BACK,
        layout=(1, 2, 2, 2, 2, 1, 2, 1, 2, 1),
    )


SECTION_KEYBOARDS = {
    "panels": panels_section_kb,
    "finance": finance_section_kb,
    "users": users_section_kb,
    "tutorials": tutorials_section_kb,
    "settings": settings_section_kb,
}


def cancel_kb() -> ReplyKeyboardMarkup:
    kb = ReplyKeyboardBuilder()
    kb.button(text=texts.BTN_CANCEL)
    kb.adjust(1)
    return kb.as_markup(resize_keyboard=True)


def copy_card_kb(card_number: str) -> InlineKeyboardMarkup:
    """One tap copies the card number (digits only, which banking apps accept)."""
    digits = "".join(ch for ch in card_number if ch.isdigit()) or card_number.strip()
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_COPY_CARD, copy_text=CopyTextButton(text=digits[:256]))
    return kb.as_markup()


def force_join_kb(channel: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    handle = channel.lstrip("@")
    kb.button(text="📢 عضویت در کانال", url=f"https://t.me/{handle}")
    kb.button(text="✅ عضو شدم", callback_data="fj_check")
    kb.adjust(1)
    return kb.as_markup()


def invoice_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_PAY, callback_data="topup_pay")
    return kb.as_markup()


def payment_methods_kb() -> InlineKeyboardMarkup:
    """Delayed and consumption credit are gated per panel by the superadmin, but
    both buttons are shown to everyone so those without the mode get a clear
    explanation rather than silently missing an option."""
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_PAY_CARD, callback_data="pay_method:card")
    kb.button(text=texts.BTN_PAY_WALLET, callback_data="pay_method:wallet")
    kb.button(text=texts.BTN_PAY_DELAYED, callback_data="pay_method:weekly")
    kb.button(text=texts.BTN_PAY_CONSUMPTION, callback_data="pay_method:consumption")
    kb.adjust(1)
    return kb.as_markup()


def bf_payment_methods_kb(offer_id: str | None = None) -> InlineKeyboardMarkup:
    """Black Friday takes a card receipt or the wallet and nothing else: no
    delayed and no consumption credit, so this is its own keyboard with its own
    callbacks and is never mixed with payment_methods_kb()."""
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_PAY_CARD, callback_data="bf_pay:card")
    wallet_callback = f"bf_pay:wallet:{offer_id}" if offer_id else "bf_pay:wallet"
    kb.button(text=texts.BTN_PAY_WALLET, callback_data=wallet_callback)
    kb.adjust(1)
    return kb.as_markup()


def bf_packages_kb(quotes, custom: bool = True) -> InlineKeyboardMarkup:
    """One button per package (label shows the gift when there is one), plus the
    free-form amount."""
    kb = InlineKeyboardBuilder()
    for quote in quotes:
        if quote.gift_gb:
            label = texts.BF_PACKAGE_LABEL.format(paid=int(quote.paid_gb), gift=int(quote.gift_gb))
        else:
            label = texts.BF_PACKAGE_LABEL_NO_GIFT.format(paid=int(quote.paid_gb))
        kb.button(text=f"{label} · {quote.total:,}", callback_data=f"bf_pkg:{int(quote.paid_gb)}")
    if custom:
        kb.button(text=texts.BTN_BF_CUSTOM, callback_data="bf_pkg:custom")
    kb.adjust(1)
    return kb.as_markup()


def bf_target_kb(panels) -> InlineKeyboardMarkup:
    """Where a chosen volume goes: one button per panel the buyer owns, plus a
    brand-new panel. `panels` is [(username, panel number or None)]."""
    kb = InlineKeyboardBuilder()
    for username, number in panels:
        if number:
            label = texts.BF_TARGET_PANEL_LABEL_NUMBERED.format(username=username, number=number)
        else:
            label = texts.BF_TARGET_PANEL_LABEL.format(username=username)
        kb.button(text=label, callback_data=f"bf_target:p:{username}")
    kb.button(text=texts.BTN_BF_NEW_PANEL, callback_data="bf_target:new")
    kb.adjust(1)
    return kb.as_markup()


def bf_server_kb(servers: list[str]) -> InlineKeyboardMarkup:
    """Which Marzban server a Black Friday new panel is created on."""
    kb = InlineKeyboardBuilder()
    for name in servers:
        kb.button(text=name, callback_data=f"bf_srv:{name}")
    kb.adjust(1)
    return kb.as_markup()


def bf_items_kb(items) -> InlineKeyboardMarkup:
    """A pay button per open debt/invoice, showing the event-rate amount."""
    kb = InlineKeyboardBuilder()
    for item in items:
        if item.kind == "debt":
            label = texts.BF_BTN_PAY_DEBT.format(username=item.ref, amount=item.discounted)
            data = f"bf_item:d:{item.ref}"
        else:
            label = texts.BF_BTN_PAY_INVOICE.format(id=item.ref, amount=item.discounted)
            data = f"bf_item:i:{item.ref}"
        kb.button(text=label, callback_data=data)
    kb.adjust(1)
    return kb.as_markup()


def bf_open_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_BF_OPEN, callback_data="bf_open")
    return kb.as_markup()


def forecast_kb(username: str, show_buy: bool, telegram_id: int | None = None) -> InlineKeyboardMarkup:
    """The daily forecast's buttons: «شارژ پنل» when it warrants one, the Black
    Friday entry during the event, and always a way to stop the daily message."""
    kb = InlineKeyboardBuilder()
    if show_buy:
        kb.button(text=texts.BTN_TOPUP_THIS_PANEL, callback_data=f"pick:topup:{username}")
    if black_friday.is_active_for(telegram_id):
        kb.button(text=texts.BTN_BF_OPEN, callback_data="bf_open")
    kb.button(text=texts.BTN_FORECAST_UNSUBSCRIBE, callback_data="fc_sub:off")
    kb.adjust(1)
    return kb.as_markup()


def forecast_subscription_kb(subscribed: bool) -> InlineKeyboardMarkup:
    """The opt-in toggle shown under the on-demand forecast."""
    kb = InlineKeyboardBuilder()
    if subscribed:
        kb.button(text=texts.BTN_FORECAST_UNSUBSCRIBE, callback_data="fc_sub:off")
    else:
        kb.button(text=texts.BTN_FORECAST_SUBSCRIBE, callback_data="fc_sub:on")
    return kb.as_markup()


def channel_reminder_kb(channel: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="📢 عضویت در کانال", url=f"https://t.me/{channel.lstrip('@')}")
    return kb.as_markup()


def invoice_due_kb() -> InlineKeyboardMarkup:
    """Preset payment deadlines, so the superadmin picks instead of typing a date."""
    from backend.bot.invoices import DUE_OPTIONS

    kb = InlineKeyboardBuilder()
    for key, (label, _) in DUE_OPTIONS.items():
        kb.button(text=label, callback_data=f"invoice_due:{key}")
    kb.adjust(1)
    return kb.as_markup()


def invoice_grant_source_kb(grants=(), *, next_page=None, can_confirm=True) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for grant in grants:
        kb.button(
            text=texts.GRANT_SOURCE_LINE.format(
                id=grant["id"], date=str(grant.get("created_at") or "")[:10] or "—",
                available=float(grant["available_gb"]),
            ),
            callback_data=f"invoice_grant:{grant['id']}",
        )
    if next_page is not None:
        kb.button(text=texts.BTN_NEXT_GRANTS, callback_data=f"invoice_grant:page:{next_page}")
    if can_confirm:
        kb.button(text=texts.BTN_INVOICE_CONFIRM_GRANTS if grants else texts.BTN_INVOICE_LINK_GRANTS,
                  callback_data="invoice_grant:link")
    kb.button(text=texts.BTN_INVOICE_NO_GRANTS, callback_data="invoice_grant:none")
    kb.adjust(1)
    return kb.as_markup()


def grant_allocation_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_GRANT_ALLOCATE, callback_data="grant_allocation:link")
    kb.button(text=texts.BTN_GRANT_GIFT, callback_data="grant_allocation:gift")
    kb.adjust(1)
    return kb.as_markup()


def invoice_kind_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_INVOICE_DELIVERED_TRAFFIC, callback_data="invoice_kind:delivered_traffic")
    kb.button(text=texts.BTN_INVOICE_NONTRAFFIC, callback_data="invoice_kind:nontraffic_service")
    kb.button(text=texts.BTN_INVOICE_EXISTING_DEBT, callback_data="invoice_kind:weekly_debt")
    kb.adjust(1)
    return kb.as_markup()


def pay_invoice_kb(invoice_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_PAY_INVOICE, callback_data=f"pay_invoice:{invoice_id}")
    return kb.as_markup()


def user_actions_kb(telegram_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_DEDUCT_WALLET, callback_data=f"usr_deduct:{telegram_id}")
    kb.button(text=texts.BTN_INVOICE_FOR_USER, callback_data=f"usr_invoice:{telegram_id}")
    kb.button(text=texts.BTN_MARK_PAID, callback_data=f"paidpick:{telegram_id}")
    kb.button(text=texts.BTN_DELETE_INVOICE, callback_data=f"usr_delinv:{telegram_id}")
    kb.button(text=texts.BTN_MESSAGE_USER, callback_data=f"msg_user:{telegram_id}")
    kb.adjust(2, 2, 1)
    return kb.as_markup()


def bills_delete_kb(items) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for bill in items:
        if bill.kind == "invoice":
            label = texts.BTN_DELETE_BILL_INVOICE.format(id=bill.invoice_id)
        else:
            label = texts.BTN_DELETE_BILL_WEEKLY.format(username=bill.username)
        kb.button(text=f"{label} — {bill.amount:,}", callback_data=f"billdel:{bill.key}")
    kb.adjust(1)
    return kb.as_markup()


def confirm_bill_delete_kb(bill) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_CONFIRM_DELETE, callback_data=f"billdelok:{bill.confirmation_key}")
    kb.button(text=texts.BTN_KEEP, callback_data="billdel_no")
    kb.adjust(1)
    return kb.as_markup()


def bills_mark_paid_kb(items) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for bill in items:
        if bill.kind == "invoice":
            label = texts.BTN_MARK_PAID_INVOICE.format(id=bill.invoice_id)
        else:
            label = texts.BTN_MARK_PAID_WEEKLY.format(username=bill.username)
        kb.button(text=f"{label} — {bill.amount:,}", callback_data=f"billpaid:{bill.key}")
    kb.adjust(1)
    return kb.as_markup()


def confirm_bill_paid_kb(bill) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_CONFIRM_MARK_PAID, callback_data=f"billpaidok:{bill.confirmation_key}")
    kb.button(text=texts.BTN_KEEP, callback_data="billpaid_no")
    kb.adjust(1)
    return kb.as_markup()


def pay_debt_kb(username: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_PAY_DEBT, callback_data=f"pay_debt:{username}")
    return kb.as_markup()


def bill_actions_kb(customer) -> InlineKeyboardMarkup | None:
    """What you can do about a customer, however many debts they have: remind
    them once for all of them, or write to them directly.

    A button per debt meant five buttons for two debts, each labelled with a
    panel name or an invoice number you had to match against the lines above.
    Nothing to offer for a debt with no Telegram ID on record — there is nobody
    to send it to."""
    if customer.telegram_id is None:
        return None
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_WARN_CUSTOMER, callback_data=f"warnall:{customer.telegram_id}")
    kb.button(text=texts.BTN_MARK_PAID, callback_data=f"paidpick:{customer.telegram_id}")
    kb.button(text=texts.BTN_DELETE_CUSTOMER_BILL, callback_data=f"delpick:{customer.telegram_id}")
    kb.button(text=texts.BTN_MESSAGE_USER, callback_data=f"msg_user:{customer.telegram_id}")
    kb.button(text=texts.BTN_SUSPEND_CUSTOMER, callback_data=f"suspcust:{customer.telegram_id}")
    kb.adjust(2, 2, 1)
    return kb.as_markup()


def bill_pay_all_kb(items) -> InlineKeyboardMarkup:
    """Pay buttons for everything one notice covers."""
    if len(items) == 1:
        return bill_pay_kb(items[0])
    kb = InlineKeyboardBuilder()
    for bill in items:
        if bill.kind == "invoice":
            label = texts.BTN_PAY_BILL_INVOICE.format(id=bill.invoice_id)
            data = f"pay_invoice:{bill.invoice_id}"
        else:
            label = texts.BTN_PAY_BILL_WEEKLY.format(username=bill.username)
            data = f"pay_debt:{bill.username}"
        kb.button(text=label, callback_data=data)
    kb.adjust(1)
    return kb.as_markup()


def bill_pay_kb(bill) -> InlineKeyboardMarkup:
    if bill.kind == "invoice":
        return pay_invoice_kb(bill.invoice_id)
    return pay_debt_kb(bill.username)


def wallet_amount_kb() -> InlineKeyboardMarkup:
    """Common top-up sizes, plus an escape hatch for anything else."""
    kb = InlineKeyboardBuilder()
    for amount in texts.WALLET_PRESETS:
        kb.button(text=f"{amount:,} تومان", callback_data=f"wallet_amt:{amount}")
    kb.button(text=texts.BTN_WALLET_CUSTOM, callback_data="wallet_amt:custom")
    kb.adjust(2, 2, 1)
    return kb.as_markup()


def topup_amount_kb() -> InlineKeyboardMarkup:
    """Common purchase sizes, plus an escape hatch for anything else."""
    kb = InlineKeyboardBuilder()
    for gb in texts.TOPUP_PRESETS:
        kb.button(text=f"{gb:,} GB", callback_data=f"topup_gb:{gb}")
    kb.button(text=texts.BTN_TOPUP_CUSTOM, callback_data="topup_gb:custom")
    kb.adjust(2, 2, 1)
    return kb.as_markup()


def wallet_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_CHARGE_WALLET, callback_data="wallet_charge")
    return kb.as_markup()


def approval_kb(request_id: int, admin_telegram_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ تأیید", callback_data=f"topup_approve:{request_id}")
    kb.button(text="❌ رد", callback_data=f"topup_reject:{request_id}")
    kb.button(text=texts.BTN_MESSAGE_USER, callback_data=f"msg_user:{admin_telegram_id}")
    kb.adjust(2, 1)
    return kb.as_markup()


def message_user_kb(telegram_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_MESSAGE_USER, callback_data=f"msg_user:{telegram_id}")
    kb.adjust(1)
    return kb.as_markup()


def _add_panel_login_buttons(kb: InlineKeyboardBuilder) -> InlineKeyboardBuilder:
    """Append the two panel-login links every panel-delivery flow offers.

    The URLs are the panel's settings, so «پنل‌های من» points at the panels
    exactly the way the shop approval and a created panel do: same labels,
    same rows, read from the same place.
    """
    from backend.utils.settings_store import DEFAULTS, get_settings

    settings = get_settings()
    for label, key in (
        (texts.BTN_PANEL_LOGIN_VPN, "bot_panel_login_vpn_url"),
        (texts.BTN_PANEL_LOGIN_DIRECT, "bot_panel_login_direct_url"),
    ):
        url = (settings.get(key) or DEFAULTS[key] or "").strip()
        if url:
            kb.button(text=label, url=url)
    return kb


def panel_login_kb() -> InlineKeyboardMarkup:
    kb = _add_panel_login_buttons(InlineKeyboardBuilder())
    kb.adjust(1)
    return kb.as_markup()


def panel_history_kb(admins) -> InlineKeyboardMarkup:
    """A history button per panel, under the list of their panels — plus the
    two login links, so «پنل‌های من» reaches their panels the same way every
    scenario that hands the panel over does."""
    kb = InlineKeyboardBuilder()
    for admin in admins:
        kb.button(
            text=f"{texts.BTN_HISTORY} · {admin['username']}",
            callback_data=f"hist:{admin['username']}",
        )
    _add_panel_login_buttons(kb)
    kb.adjust(1)
    return kb.as_markup()


def panel_note_kb(admins) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for admin in admins:
        kb.button(text=f"📝 {admin['username']}", callback_data=f"panel_note:{admin['username']}")
    kb.adjust(1)
    return kb.as_markup()


def invoice_panel_picker_kb(admins) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for admin in admins:
        kb.button(text=f"▪️ {admin.username}", callback_data=f"invoice_panel:{admin.username}")
    kb.adjust(1)
    return kb.as_markup()


def admin_panel_note_picker_kb(admins) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for admin in admins:
        kb.button(text=f"📝 {admin.username}", callback_data=f"admin_panel_note:{admin.username}")
    kb.adjust(1)
    return kb.as_markup()


def panel_picker_kb(admins, action: str) -> InlineKeyboardMarkup:
    """One button per panel. `action` routes the choice (e.g. 'topup', 'pwd')."""
    kb = InlineKeyboardBuilder()
    for a in admins:
        kb.button(text=f"▪️ {a['username']}", callback_data=f"pick:{action}:{a['username']}")
    kb.adjust(1)
    return kb.as_markup()


def panel_name_picker_kb(panel_names) -> InlineKeyboardMarkup:
    """Choose which Marzban panel a newly provisioned reseller belongs to.

    The callback carries the panel's position, not its name: Telegram caps
    callback_data at 64 bytes and a Persian panel name would blow past that.
    """
    kb = InlineKeyboardBuilder()
    for index, name in enumerate(panel_names):
        kb.button(text=f"▪️ {name}", callback_data=f"newadmin_panel:{index}")
    kb.adjust(1)
    return kb.as_markup()


def tutorials_delete_kb(tutorials) -> InlineKeyboardMarkup:
    """Same list as browsing, but each row arms a deletion instead of opening."""
    kb = InlineKeyboardBuilder()
    for t in tutorials:
        kb.button(text=f"🗑 {t.title}", callback_data=f"tutorial_del:{t.id}")
    kb.adjust(1)
    return kb.as_markup()


def confirm_delete_tutorial_kb(tutorial_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_CONFIRM_DELETE, callback_data=f"tutorial_del_yes:{tutorial_id}")
    kb.button(text=texts.BTN_KEEP, callback_data="tutorial_del_no")
    kb.adjust(1)
    return kb.as_markup()


def topup_panel_kb(username: str) -> InlineKeyboardMarkup:
    """Attached to low-traffic warnings so the admin can jump straight to topping
    up the panel the warning is about."""
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_TOPUP_THIS_PANEL, callback_data=f"pick:topup:{username}")
    return kb.as_markup()


def tutorials_list_kb(tutorials) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for t in tutorials:
        kb.button(text=t.title, callback_data=f"tutorial:{t.id}")
    kb.adjust(1)
    return kb.as_markup()


# ---------------------------------------------------------------------------
# Shop keyboards
# ---------------------------------------------------------------------------

def shop_amount_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for gb in texts.TOPUP_PRESETS:
        kb.button(text=f"{gb:,} GB", callback_data=f"shop_gb:{gb}")
    kb.button(text=texts.BTN_TOPUP_CUSTOM, callback_data="shop_gb:custom")
    kb.adjust(2, 2, 1)
    return kb.as_markup()


def shop_panel_kb(panels: list[str]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for p in panels:
        kb.button(text=p, callback_data=f"shop_panel:{p}")
    kb.adjust(1)
    return kb.as_markup()


def panel_request_approval_kb(request_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_APPROVE_REQUEST, callback_data=f"panel_req_approve:{request_id}")
    kb.button(text=texts.BTN_REJECT_REQUEST, callback_data=f"panel_req_reject:{request_id}")
    kb.adjust(2)
    return kb.as_markup()


def bot_requests_kb(requests: list[dict]) -> InlineKeyboardMarkup:
    """The open «درخواست ربات» entries.

    Tapping one starts the create-bot flow for whoever asked. The token and the
    domain stay with the superadmin: the bot runs on infrastructure they
    control, and a buyer handing over a BotFather token over Telegram would
    give away a credential they may not know they are giving away.
    """
    kb = InlineKeyboardBuilder()
    for r in requests:
        label = r.get("username") or str(r.get("telegram_id"))
        kb.button(text=str(label), callback_data=f"bot_req:{r['id']}")
    kb.adjust(1)
    return kb.as_markup()


def bot_ask_kb(action: str, ref: int | str) -> InlineKeyboardMarkup:
    """The yes/no that opens the create-bot flow, for a new admin (`ref` is the
    admin id) or an existing one."""
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_MAKE_BOT, callback_data=f"{action}:{ref}")
    kb.button(text=texts.BTN_SKIP_BOT, callback_data="bot_skip")
    kb.adjust(2)
    return kb.as_markup()


def admin_picker_kb(admins, action: str) -> InlineKeyboardMarkup:
    """Pick a panel admin, for whatever `action` then does."""
    kb = InlineKeyboardBuilder()
    for a in admins:
        kb.button(text=a.username, callback_data=f"{action}:{a.id}")
    kb.adjust(1)
    return kb.as_markup()


def referral_codes_kb(codes: list[dict]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for c in codes:
        status = "فعال" if c["enabled"] else "غیرفعال"
        label = f"{c['code']} ({status})"
        kb.button(text=label, callback_data=f"ref_disable:{c['id']}")
    kb.adjust(1)
    return kb.as_markup()


def referral_skip_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_SKIP, callback_data="shop_skip_referral")
    kb.adjust(1)
    return kb.as_markup()


def delete_admin_confirm_kb(username: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.DELETE_ADMIN_YES, callback_data=f"del_admin_yes:{username}")
    kb.button(text=texts.DELETE_ADMIN_NO, callback_data="del_admin_no")
    kb.adjust(2)
    return kb.as_markup()


def referral_request_approval_kb(request_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_APPROVE_REFERRAL, callback_data=f"ref_req_approve:{request_id}")
    kb.button(text=texts.BTN_REJECT_REFERRAL, callback_data=f"ref_req_reject:{request_id}")
    kb.adjust(2)
    return kb.as_markup()


def bots_to_delete_kb(bots) -> InlineKeyboardMarkup:
    """One button per connected sales bot, for «حذف کامل ربات»."""
    kb = InlineKeyboardBuilder()
    for b in bots:
        label = f"@{b.bot_username}" if b.bot_username else b.name
        kb.button(text=label, callback_data=f"botdel:{b.id}")
    kb.adjust(1)
    return kb.as_markup()


def confirm_delete_bot_kb(bot_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_DELETE_BOT_WITH_BACKUP, callback_data=f"botdelok:{bot_id}:1")
    kb.button(text=texts.BTN_DELETE_BOT_NO_BACKUP, callback_data=f"botdelok:{bot_id}:0")
    kb.button(text=texts.BTN_DELETE_BOT_CANCEL, callback_data="botdel_no")
    kb.adjust(1)
    return kb.as_markup()


def confirm_suspend_kb(admin_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_SUSPEND_CONFIRM, callback_data=f"suspok:{admin_id}")
    kb.button(text=texts.BTN_SUSPEND_CANCEL, callback_data="susp_no")
    kb.adjust(1)
    return kb.as_markup()


def suspended_admins_kb(rows) -> InlineKeyboardMarkup:
    """One button per suspended sub-admin, for «وصل کاربران ساب‌ادمین»."""
    kb = InlineKeyboardBuilder()
    for r in rows:
        kb.button(
            text=f"{r['admin_username']} ({r['pending']})",
            callback_data=f"unsusp:{r['admin_username']}",
        )
    kb.adjust(1)
    return kb.as_markup()


def confirm_unsuspend_kb(username: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_UNSUSPEND_CONFIRM, callback_data=f"unsuspok:{username}")
    kb.button(text=texts.BTN_SUSPEND_CANCEL, callback_data="susp_no")
    kb.adjust(1)
    return kb.as_markup()


def metered_admins_kb(admins, metered_ids: set[int]) -> InlineKeyboardMarkup:
    """«⚡ ادمین ویژه»: one button per Marzban sub-admin, ✅ on metered ones."""
    kb = InlineKeyboardBuilder()
    for a in admins:
        mark = "✅ " if a.id in metered_ids else ""
        kb.button(text=f"{mark}{a.username}", callback_data=f"met:{a.id}")
    kb.adjust(2)
    return kb.as_markup()


def confirm_metered_kb(admin_id: int, turning_on: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if turning_on:
        kb.button(text=texts.BTN_METERED_ON, callback_data=f"meton:{admin_id}")
    else:
        kb.button(text=texts.BTN_METERED_OFF, callback_data=f"metoff:{admin_id}")
    kb.button(text=texts.BTN_METERED_CANCEL, callback_data="met_no")
    kb.adjust(1)
    return kb.as_markup()


# ---- «نماینده» (reseller) management -------------------------------------------

RESELLER_PAGE_SIZE = 8


def reseller_picker_kb(
    items: list[tuple[int, str]], pick: str, nav: str, page: int = 0
) -> InlineKeyboardMarkup:
    """One button per (id, label), a page at a time. A tap sends `<pick>:<id>`;
    the arrows send `<nav>:<page>`."""
    last = max(0, (len(items) - 1) // RESELLER_PAGE_SIZE)
    page = max(0, min(page, last))
    kb = InlineKeyboardBuilder()
    for item_id, label in items[page * RESELLER_PAGE_SIZE : (page + 1) * RESELLER_PAGE_SIZE]:
        kb.button(text=label, callback_data=f"{pick}:{item_id}")
    kb.adjust(1)
    arrows = InlineKeyboardBuilder()
    if page:
        arrows.button(text=texts.BTN_RS_PREV, callback_data=f"{nav}:{page - 1}")
    if page < last:
        arrows.button(text=texts.BTN_RS_NEXT, callback_data=f"{nav}:{page + 1}")
    if page or page < last:
        kb.attach(arrows)
    return kb.as_markup()


def reseller_panels_kb(names: list[str], selected: list[str], toggle: str, done: str) -> InlineKeyboardMarkup:
    """Panel toggles (a tick marks the chosen ones) and the «ادامه» button."""
    kb = InlineKeyboardBuilder()
    for index, name in enumerate(names):
        mark = "✅ " if name in selected else ""
        kb.button(text=f"{mark}{name}", callback_data=f"{toggle}:{index}")
    kb.adjust(2)
    kb.row(InlineKeyboardButton(text=texts.BTN_RS_CONTINUE, callback_data=done))
    return kb.as_markup()


def reseller_bot_choice_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_RS_BOT_YES, callback_data="rsg_bot:1")
    kb.button(text=texts.BTN_RS_BOT_NO, callback_data="rsg_bot:0")
    kb.adjust(1)
    return kb.as_markup()


def reseller_actions_kb(reseller_id: int, has_bot: bool, can_have_bot: bool = True) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_RS_MEMBERS, callback_data=f"rsl_mem:{reseller_id}")
    kb.button(text=texts.BTN_RS_PANELS, callback_data=f"rsl_pan:{reseller_id}")
    if can_have_bot:
        kb.button(text=texts.BTN_RS_TOKEN, callback_data=f"rsl_tok:{reseller_id}")
        if has_bot:
            kb.button(text=texts.BTN_RS_REMOVE_BOT, callback_data=f"rsl_rmbot:{reseller_id}")
    kb.button(text=texts.BTN_RS_REVOKE, callback_data=f"rsl_rev:{reseller_id}")
    if can_have_bot:
        kb.adjust(2, 2 if has_bot else 1, 1)
    else:
        # A reseller under another never runs a bot of their own.
        kb.adjust(2, 1)
    return kb.as_markup()


def reseller_members_kb(reseller_id: int, members: list[dict]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for member in members[:40]:
        kb.button(text=f"➖ {member['username']}", callback_data=f"rsl_det:{reseller_id}:{member['admin_id']}")
    kb.adjust(2)
    kb.row(InlineKeyboardButton(text=texts.BTN_RS_ATTACH, callback_data=f"rsl_attach:{reseller_id}"))
    kb.row(InlineKeyboardButton(text=texts.BTN_RS_BACK, callback_data=f"rsl_open:{reseller_id}"))
    return kb.as_markup()


def reseller_revoke_kb(reseller_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_RS_REVOKE_YES, callback_data=f"rsl_revok:{reseller_id}")
    kb.button(text=texts.BTN_RS_BACK, callback_data=f"rsl_open:{reseller_id}")
    kb.adjust(1)
    return kb.as_markup()


def financial_lock_unlock_kb(admin_id: int, token: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(
        text=texts.BTN_FINANCIAL_UNLOCK,
        callback_data=f"finunlock:{admin_id}:{token}",
    )
    return kb.as_markup()


def reseller_attach_confirm_kb(reseller_id: int, admin_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(
        text=texts.BTN_RS_ATTACH_CONFIRM,
        callback_data=f"rsl_attok:{reseller_id}:{admin_id}",
    )
    kb.button(
        text=texts.BTN_RS_ATTACH_CANCEL,
        callback_data=f"rsl_attno:{reseller_id}:{admin_id}",
    )
    kb.adjust(1)
    return kb.as_markup()
