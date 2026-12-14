"""Reply and inline keyboards of a reseller's bot.

Every callback_data is built here and stays well under Telegram's 64 bytes: an
id or a code of at most 24 ASCII characters after a short prefix. Nothing the
user typed is ever put in one.
"""

from __future__ import annotations

import logging
import re

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder

from backend.bot import texts

logger = logging.getLogger(__name__)

PAGE_SIZE = 8

GUEST_LABELS = (
    texts.BTN_RB_BUY,
    texts.BTN_RB_SUPPORT,
)
MEMBER_LABELS = (
    texts.BTN_RB_TOPUP,
    texts.BTN_RB_BUY,
    texts.BTN_RB_MY_PANELS,
    texts.BTN_RB_PASSWORD,
    texts.BTN_RB_REQUEST_BOT,
    texts.BTN_RB_SUPPORT,
)
OWNER_LABELS = (
    texts.BTN_RB_RECEIPTS,
    texts.BTN_RB_SALES,
    texts.BTN_RB_MEMBERS,
    texts.BTN_RB_CODES,
    texts.BTN_RB_SETTINGS,
    texts.BTN_RB_OCCASION,
    texts.BTN_RB_BOT_REQUESTS,
)
# The taps that must never be swallowed as the answer to a question: every
# label of this bot's menus, plus Cancel and the code step's skip.
MENU_TEXTS = frozenset(GUEST_LABELS + MEMBER_LABELS + OWNER_LABELS + (texts.BTN_CANCEL, texts.BTN_RB_NO_CODE))


def _reply(labels, layout) -> ReplyKeyboardMarkup:
    kb = ReplyKeyboardBuilder()
    for label in labels:
        kb.button(text=label)
    kb.adjust(*layout)
    return kb.as_markup(resize_keyboard=True)


def guest_menu_kb() -> ReplyKeyboardMarkup:
    return _reply(GUEST_LABELS, (2,))


def member_menu_kb() -> ReplyKeyboardMarkup:
    return _reply(MEMBER_LABELS, (2, 2, 2))


def owner_menu_kb() -> ReplyKeyboardMarkup:
    return _reply(OWNER_LABELS, (2, 2, 2, 1))


def menu_for(role: str) -> ReplyKeyboardMarkup:
    if role == "owner":
        return owner_menu_kb()
    return member_menu_kb() if role == "member" else guest_menu_kb()


def code_step_kb() -> ReplyKeyboardMarkup:
    return _reply((texts.BTN_RB_NO_CODE, texts.BTN_CANCEL), (1, 1))


def cancel_kb() -> ReplyKeyboardMarkup:
    return _reply((texts.BTN_CANCEL,), (1,))


# ------------------------------------------------------------------ the login addresses


def reseller_login_kb(slug: str | None) -> InlineKeyboardMarkup | None:
    """One link button per login address of this reseller (`/r/<slug>/login`,
    never the panel's own path), the way the main bot's `panel_login_kb` does
    for the main panel. None when there is nothing to link to, so a caller can
    send its message without a keyboard; it never raises, as the message it
    goes under (a login) matters more than the buttons."""
    if not slug:
        return None
    try:
        from backend.bot import reseller

        links = reseller.login_buttons(slug)
    except Exception:
        logger.warning("login buttons of %s could not be built", slug, exc_info=True)
        return None
    if not links:
        return None
    kb = InlineKeyboardBuilder()
    for label, url in links:
        kb.button(text=label, url=url)
    kb.adjust(1)
    return kb.as_markup()


_TG_USERNAME = re.compile(r"[A-Za-z0-9_]{3,32}")


def message_user_kb(username: str | None) -> InlineKeyboardMarkup | None:
    """«💬 پیام به کاربر»: a link to the person's chat. Only for someone with a
    Telegram username (there is no link to one without it)."""
    if not username or not _TG_USERNAME.fullmatch(username):
        return None
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_RB_MESSAGE_USER, url=f"https://t.me/{username}")
    kb.adjust(1)
    return kb.as_markup()


# ------------------------------------------------------------------ guest and member: buying


def buy_code_kb() -> InlineKeyboardMarkup:
    """The «no discount code» skip of the purchase flow."""
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_RB_NO_CODE, callback_data="rbg_nc")
    kb.adjust(1)
    return kb.as_markup()


# ------------------------------------------------------------------ member


def panel_picker_kb(members: list[dict], action: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for member in members:
        kb.button(text=f"▪️ {member['username']}", callback_data=f"rbp:{action}:{member['admin_id']}")
    kb.adjust(1)
    return kb.as_markup()


# ------------------------------------------------------------------ owner: receipts


def receipt_review_kb(topup_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_RB_APPROVE, callback_data=f"rbt_ok:{topup_id}")
    kb.button(text=texts.BTN_RB_REJECT, callback_data=f"rbt_no:{topup_id}")
    kb.adjust(2)
    return kb.as_markup()


def sale_review_kb(sale_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_RB_APPROVE, callback_data=f"rbn_ok:{sale_id}")
    kb.button(text=texts.BTN_RB_REJECT, callback_data=f"rbn_no:{sale_id}")
    kb.adjust(2)
    return kb.as_markup()


def sale_reason_kb(sale_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_RB_SALE_SKIP, callback_data=f"rbn_sk:{sale_id}")
    kb.adjust(1)
    return kb.as_markup()


def bot_request_kb(request_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_RB_APPROVE, callback_data=f"rbq_ok:{request_id}")
    kb.button(text=texts.BTN_RB_REJECT, callback_data=f"rbq_no:{request_id}")
    kb.adjust(2)
    return kb.as_markup()


# ------------------------------------------------------------------ owner: members


def _pager(kb: InlineKeyboardBuilder, prefix: str, page: int, last: int) -> None:
    arrows = []
    if page > 0:
        arrows.append(InlineKeyboardButton(text=texts.BTN_RS_PREV, callback_data=f"{prefix}:{page - 1}"))
    if page < last:
        arrows.append(InlineKeyboardButton(text=texts.BTN_RS_NEXT, callback_data=f"{prefix}:{page + 1}"))
    if arrows:
        kb.row(*arrows)


def members_kb(members: list[dict], page: int = 0) -> InlineKeyboardMarkup:
    last = max(0, (len(members) - 1) // PAGE_SIZE)
    page = max(0, min(page, last))
    kb = InlineKeyboardBuilder()
    for member in members[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]:
        mark = "🔒 " if member.get("locked") else ("⏸ " if not member.get("is_active") else "")
        kb.button(text=f"{mark}{member['username']}", callback_data=f"rbm:{member['admin_id']}")
    kb.adjust(2)
    _pager(kb, "rbm_pg", page, last)
    return kb.as_markup()


def member_actions_kb(member: dict) -> InlineKeyboardMarkup:
    admin_id = member["admin_id"]
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_RB_GRANT, callback_data=f"rbm_gr:{admin_id}")
    if member.get("locked"):
        kb.button(text=texts.BTN_RB_UNLOCK, callback_data=f"rbm_ul:{admin_id}")
    else:
        kb.button(text=texts.BTN_RB_LOCK, callback_data=f"rbm_lk:{admin_id}")
    if member.get("is_active"):
        kb.button(text=texts.BTN_RB_DISABLE, callback_data=f"rbm_di:{admin_id}")
    else:
        kb.button(text=texts.BTN_RB_ENABLE, callback_data=f"rbm_en:{admin_id}")
    kb.button(text=texts.BTN_RS_BACK, callback_data="rbm_pg:0")
    kb.adjust(1, 2, 1)
    return kb.as_markup()


# ------------------------------------------------------------------ owner: codes


def codes_kb(codes: list[dict], page: int = 0) -> InlineKeyboardMarkup:
    last = max(0, (len(codes) - 1) // PAGE_SIZE)
    page = max(0, min(page, last))
    kb = InlineKeyboardBuilder()
    for code in codes[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]:
        mark = "" if code["enabled"] else "⏸ "
        kb.button(text=f"{mark}{code['code']} — {code['percent']}٪", callback_data=f"rbc:{code['code']}")
    kb.adjust(1)
    _pager(kb, "rbc_pg", page, last)
    kb.row(InlineKeyboardButton(text=texts.BTN_RB_ADD_CODE, callback_data="rbc_add"))
    return kb.as_markup()


def code_actions_kb(code: dict) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(
        text=texts.BTN_RB_DISABLE if code["enabled"] else texts.BTN_RB_ENABLE,
        callback_data=f"rbc_t:{code['code']}",
    )
    kb.button(text=texts.BTN_RB_DELETE, callback_data=f"rbc_d:{code['code']}")
    kb.button(text=texts.BTN_RS_BACK, callback_data="rbc_pg:0")
    kb.adjust(2, 1)
    return kb.as_markup()


# ------------------------------------------------------------------ owner: settings, occasion

SETTING_KEYS = ("card_number", "card_holder", "min_gb", "max_gb", "price_per_gb")
_SETTING_LABELS = {
    "card_number": texts.BTN_RB_SET_CARD,
    "card_holder": texts.BTN_RB_SET_HOLDER,
    "min_gb": texts.BTN_RB_SET_MIN,
    "max_gb": texts.BTN_RB_SET_MAX,
    "price_per_gb": texts.BTN_RB_SET_PRICE,
}


def settings_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for key in SETTING_KEYS:
        kb.button(text=_SETTING_LABELS[key], callback_data=f"rbs:{key}")
    kb.adjust(1, 1, 2, 1)
    return kb.as_markup()


def occasion_kb(enabled: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=texts.BTN_RB_OCCASION_OFF if enabled else texts.BTN_RB_OCCASION_ON, callback_data="rbo_t")
    kb.adjust(1)
    return kb.as_markup()
