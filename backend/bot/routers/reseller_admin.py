"""Superadmin: give someone «نمایندگی» and manage the resellers.

The rules and the database work live in backend.bot.reseller; this is the
buttons. Two entries, both in the users section:

* «🤝 دادن نمایندگی» — pick a sub-admin, pick the panels they may build on,
  say whether they also get a top-up bot (and take its token), done;
* «👥 نماینده‌ها» — one inline screen per reseller: members (attach/detach),
  panels, bot token, revoke.
"""

from __future__ import annotations

import html
import logging

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from backend.bot import keyboards, reseller, reseller_runtime, texts
from backend.bot.filters import SuperadminFilter
from backend.bot.nav import ALL_MENU_TEXTS, remember_section, superadmin_kb
from backend.bot.reseller import ResellerError
from backend.bot.states import GrantReseller, ResellerManage
from backend.bot.units import bytes_to_gb
from backend.db import crud, engin

router = Router(name="reseller_admin")
router.message.filter(SuperadminFilter())
router.callback_query.filter(SuperadminFilter())
logger = logging.getLogger(__name__)


# ---- small helpers -------------------------------------------------------------


def _marzban_panels() -> list[str]:
    with engin.sessionLocal() as session:
        return sorted(
            p.name for p in crud.get_all_panels(session) if p.panel_type == "marzban" and p.is_active
        )


def _free_admins() -> list[tuple[int, str]]:
    """Active sub-admins on a Marzban panel that belong to no reseller yet."""
    panels = set(_marzban_panels())
    taken = reseller.taken_admin_ids()
    with engin.sessionLocal() as session:
        admins = crud.get_all_admins(session)
    return sorted(
        ((a.id, a.username) for a in admins if a.is_active and a.panel in panels and a.id not in taken),
        key=lambda item: item[1].lower(),
    )


def _admin(admin_id: int):
    with engin.sessionLocal() as session:
        return crud.get_admin_by_id(session, admin_id)


async def _edit(message: Message, text: str, **kwargs) -> None:
    try:
        await message.edit_text(text, **kwargs)
    except Exception:
        pass


def _failure(exc: ResellerError) -> str:
    detail = f"{texts.RS_ERROR_FA.get(exc.code, '')} ({exc.message})"
    return texts.RS_FAILED.format(error=html.escape(detail))


def _links(slug: str) -> str:
    return "\n".join(html.escape(link) for link in reseller.login_links(slug))


# ---- «🤝 دادن نمایندگی» ----------------------------------------------------------


@router.message(F.text == texts.BTN_GRANT_RESELLER)
async def start_grant(message: Message, state: FSMContext) -> None:
    remember_section(message.from_user.id, "users")
    await state.clear()
    items = _free_admins()
    if not items:
        await message.answer(texts.RS_NO_CANDIDATES, reply_markup=superadmin_kb(message.from_user.id))
        return
    await state.set_state(GrantReseller.pick_admin)
    await message.answer(texts.RS_PICK_ADMIN, reply_markup=keyboards.reseller_picker_kb(items, "rsg_pick", "rsg_pg"))


@router.callback_query(F.data.startswith("rsg_pg:"), GrantReseller.pick_admin)
async def grant_page(call: CallbackQuery) -> None:
    await call.answer()
    page = int(call.data.split(":", 1)[1])
    await _edit(call.message, texts.RS_PICK_ADMIN, reply_markup=keyboards.reseller_picker_kb(
        _free_admins(), "rsg_pick", "rsg_pg", page))


@router.callback_query(F.data.startswith("rsg_pick:"), GrantReseller.pick_admin)
async def grant_pick_admin(call: CallbackQuery, state: FSMContext) -> None:
    admin_id = int(call.data.split(":", 1)[1])
    admin = _admin(admin_id)
    if admin is None or admin_id not in {i for i, _ in _free_admins()}:
        await call.answer(texts.RS_GONE, show_alert=True)
        return
    await call.answer()
    choices = _marzban_panels()
    selected = [admin.panel] if admin.panel in choices else []
    await state.update_data(rsg_admin_id=admin_id, rsg_choices=choices, rsg_selected=selected)
    await state.set_state(GrantReseller.pick_panels)
    await _edit(
        call.message, texts.RS_PICK_PANELS.format(username=html.escape(admin.username)),
        reply_markup=keyboards.reseller_panels_kb(choices, selected, "rsg_tog", "rsg_panels_ok"),
    )


@router.callback_query(F.data.startswith("rsg_tog:"), GrantReseller.pick_panels)
async def grant_toggle_panel(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    choices, selected = data.get("rsg_choices") or [], list(data.get("rsg_selected") or [])
    index = int(call.data.split(":", 1)[1])
    if index >= len(choices):
        await call.answer(texts.PANEL_CHOICE_EXPIRED, show_alert=True)
        return
    name = choices[index]
    selected = [n for n in selected if n != name] if name in selected else selected + [name]
    await state.update_data(rsg_selected=selected)
    await call.answer()
    try:
        await call.message.edit_reply_markup(
            reply_markup=keyboards.reseller_panels_kb(choices, selected, "rsg_tog", "rsg_panels_ok")
        )
    except Exception:
        pass


@router.callback_query(F.data == "rsg_panels_ok", GrantReseller.pick_panels)
async def grant_panels_done(call: CallbackQuery, state: FSMContext) -> None:
    if not (await state.get_data()).get("rsg_selected"):
        await call.answer(texts.RS_PANELS_NONE, show_alert=True)
        return
    await call.answer()
    await state.set_state(GrantReseller.ask_bot)
    await _edit(call.message, texts.RS_ASK_BOT, reply_markup=keyboards.reseller_bot_choice_kb())


@router.callback_query(F.data.startswith("rsg_bot:"), GrantReseller.ask_bot)
async def grant_bot_choice(call: CallbackQuery, state: FSMContext) -> None:
    await call.answer()
    if call.data.endswith(":1"):
        await state.set_state(GrantReseller.token)
        await call.message.answer(texts.RS_ASK_TOKEN, reply_markup=keyboards.cancel_kb())
        return
    await _finish_grant(call.message, state, call.from_user.id)


@router.message(GrantReseller.token, ~F.text.in_(ALL_MENU_TEXTS))
async def grant_token(message: Message, state: FSMContext) -> None:
    token = (message.text or "").strip()
    # The token is a credential: keep it out of the chat history.
    try:
        await message.delete()
    except Exception:
        pass
    checked = await _checked_token(message, token, None)
    if checked is None:
        return
    await _finish_grant(message, state, message.from_user.id, token, checked)


async def _checked_token(message: Message, token: str, reseller_id: int | None) -> str | None:
    """The bot's username if Telegram accepts `token` and nobody else has it."""
    if reseller.bot_token_in_use(token, except_reseller=reseller_id):
        await message.answer(texts.RS_TOKEN_IN_USE)
        return None
    await message.answer(texts.RS_TOKEN_CHECKING)
    try:
        return await reseller.verify_bot_token(token)
    except ResellerError as exc:
        await message.answer(texts.RS_TOKEN_BAD.format(error=html.escape(exc.message)))
        return None


async def _finish_grant(
    message: Message, state: FSMContext, user_id: int, token: str | None = None, bot_username: str | None = None
) -> None:
    data = await state.get_data()
    await state.clear()
    try:
        row = reseller.grant_reseller(
            data["rsg_admin_id"], panels=data["rsg_selected"], granted_by=user_id,
            bot_token=token, bot_username=bot_username,
        )
    except ResellerError as exc:
        await message.answer(_failure(exc), reply_markup=superadmin_kb(user_id))
        return
    await reseller_runtime.apply(row["admin_id"])
    await message.answer(
        texts.RS_GRANTED.format(
            username=html.escape(row["username"]), brand=html.escape(row["brand_name"] or row["username"]),
            panels=html.escape(", ".join(reseller.allowed_panels(row["admin_id"]))),
            bot_line=texts.RS_BOT_LINE_ON.format(bot=html.escape(row["bot_username"]))
            if row["bot_enabled"] else texts.RS_BOT_LINE_OFF,
            links=_links(row["slug"]),
        ),
        reply_markup=superadmin_kb(user_id),
    )


# ---- «👥 نماینده‌ها» -------------------------------------------------------------


def _reseller_items() -> list[tuple[int, str]]:
    """The picker's rows: a nested one is named with the reseller above it, so
    the superadmin can tell the two apart at a glance."""
    items = []
    for r in reseller.list_resellers():
        totals = reseller.subtree_totals(r["admin_id"])
        name = f"{r['username']} ({totals['subtree_admins']} ادمین · {totals['subtree_granted_gb']:.2f} GB مستقیم)"
        level = reseller.level_of(r["admin_id"])
        if level > 1:
            above = reseller.parent_of(r["admin_id"])
            parent = reseller.get(above) if above is not None else None
            if parent:
                name = (
                    f"{r['username']} ← {parent['username']} · سطح {level} "
                    f"({totals['subtree_admins']} ادمین، {totals['subtree_granted_gb']:.2f} GB مستقیم)"
                )
        items.append((r["admin_id"], name))
    return items


@router.message(F.text == texts.BTN_RESELLERS)
async def list_resellers(message: Message, state: FSMContext) -> None:
    remember_section(message.from_user.id, "users")
    await state.clear()
    items = _reseller_items()
    if not items:
        await message.answer(texts.RS_NONE_YET, reply_markup=superadmin_kb(message.from_user.id))
        return
    await message.answer(
        texts.RS_LIST_TITLE.format(count=len(items)),
        reply_markup=keyboards.reseller_picker_kb(items, "rsl_open", "rsl_pg"),
    )


@router.callback_query(F.data.startswith("rsl_pg:"))
async def list_page(call: CallbackQuery) -> None:
    await call.answer()
    items = _reseller_items()
    await _edit(call.message, texts.RS_LIST_TITLE.format(count=len(items)),
                reply_markup=keyboards.reseller_picker_kb(items, "rsl_open", "rsl_pg", int(call.data.split(":", 1)[1])))


async def _show_detail(call: CallbackQuery, reseller_id: int) -> None:
    row = reseller.get_active(reseller_id)
    if row is None:
        await _edit(call.message, texts.RS_GONE)
        return
    stats = reseller.stats(reseller_id)
    level = reseller.level_of(reseller_id)
    above = reseller.parent_of(reseller_id)
    parent = reseller.get(above) if above is not None else None
    totals = reseller.subtree_totals(reseller_id)
    tree = texts.RS_DETAIL_TREE.format(
        level=level,
        parent=texts.RS_DETAIL_PARENT.format(parent=html.escape(parent["username"])) if parent else "",
        admins=totals["subtree_admins"], gb=totals["subtree_granted_gb"],
    )
    await _edit(
        call.message,
        texts.RS_DETAIL.format(
            username=html.escape(row["username"]), brand=html.escape(row["brand_name"] or row["username"]),
            theme=row["theme"], members=stats["members"],
            panels=html.escape(", ".join(reseller.allowed_panels(reseller_id))),
            bot=texts.RS_BOT_ON.format(bot=html.escape(row["bot_username"])) if row["bot_enabled"] else texts.RS_BOT_NONE,
            pending_gb=bytes_to_gb(stats["uninvoiced_grant_bytes"]), links=_links(row["slug"]),
        ) + "\n" + tree,
        reply_markup=keyboards.reseller_actions_kb(reseller_id, bool(row["bot_enabled"]), level == 1),
    )


@router.callback_query(F.data.startswith("rsl_open:"))
async def open_reseller(call: CallbackQuery, state: FSMContext) -> None:
    await call.answer()
    await state.clear()
    await _show_detail(call, int(call.data.split(":", 1)[1]))


# members --------------------------------------------------------------------------


async def _show_members(call: CallbackQuery, reseller_id: int) -> None:
    row = reseller.get_active(reseller_id)
    if row is None:
        await _edit(call.message, texts.RS_GONE)
        return
    rows = reseller.members(reseller_id)
    name = html.escape(row["username"])
    title = texts.RS_MEMBERS_TITLE.format(username=name, count=len(rows)) if rows else texts.RS_MEMBERS_NONE.format(username=name)
    await _edit(call.message, title, reply_markup=keyboards.reseller_members_kb(reseller_id, rows))


@router.callback_query(F.data.startswith("rsl_mem:"))
async def members_screen(call: CallbackQuery) -> None:
    await call.answer()
    await _show_members(call, int(call.data.split(":", 1)[1]))


@router.callback_query(F.data.startswith("rsl_det:"))
async def detach_member(call: CallbackQuery) -> None:
    _, reseller_id, admin_id = call.data.split(":")
    member = reseller.member_of(int(reseller_id), int(admin_id))
    owner = reseller.get_active(int(reseller_id))
    try:
        await reseller.detach(int(reseller_id), int(admin_id))
    except ResellerError as exc:
        await call.answer(texts.RS_ERROR_FA.get(exc.code, ""), show_alert=True)
        return
    await call.answer()
    if member and owner:
        await call.message.answer(texts.RS_DETACHED.format(
            member=html.escape(member["username"]), username=html.escape(owner["username"])))
    await _show_members(call, int(reseller_id))


def _attach_items(reseller_id: int) -> list[tuple[int, str]]:
    return [(i, name) for i, name in _free_admins() if i != reseller_id]


@router.callback_query(F.data.startswith("rsl_attach:"))
async def attach_screen(call: CallbackQuery) -> None:
    await call.answer()
    reseller_id = int(call.data.split(":", 1)[1])
    row = reseller.get_active(reseller_id)
    items = _attach_items(reseller_id)
    if row is None or not items:
        await call.message.answer(texts.RS_ATTACH_NONE)
        return
    await _edit(
        call.message, texts.RS_ATTACH_PICK.format(username=html.escape(row["username"])),
        reply_markup=keyboards.reseller_picker_kb(items, f"rsl_att:{reseller_id}", f"rsl_attpg:{reseller_id}"),
    )


@router.callback_query(F.data.startswith("rsl_attpg:"))
async def attach_page(call: CallbackQuery) -> None:
    await call.answer()
    _, reseller_id, page = call.data.split(":")
    row = reseller.get_active(int(reseller_id))
    if row is None:
        await _edit(call.message, texts.RS_GONE)
        return
    await _edit(
        call.message, texts.RS_ATTACH_PICK.format(username=html.escape(row["username"])),
        reply_markup=keyboards.reseller_picker_kb(
            _attach_items(int(reseller_id)), f"rsl_att:{reseller_id}", f"rsl_attpg:{reseller_id}", int(page)),
    )


@router.callback_query(F.data.startswith("rsl_att:"))
async def attach_member(call: CallbackQuery, state: FSMContext) -> None:
    _, reseller_id, admin_id = call.data.split(":")
    reseller_id, admin_id = int(reseller_id), int(admin_id)
    await call.answer()
    try:
        preview = reseller.preview_attach(reseller_id, admin_id)
    except ResellerError as exc:
        await call.message.answer(_failure(exc))
        return
    if not preview.get("can_attach"):
        await call.message.answer(_failure(ResellerError(
            "conflict", " · ".join(preview.get("blockers") or ["امکان انتقال وجود ندارد"])
        )))
        return
    if preview.get("weekly_mode"):
        owner = reseller.get_active(reseller_id)
        prompt = await call.message.answer(
            texts.RS_ATTACH_WEEKLY_CONFIRM.format(
                member=html.escape(preview["username"]),
                username=html.escape(owner["username"] if owner else ""),
                weekly_mode=html.escape(str(preview["weekly_mode"])),
                debt=int(preview.get("debt_toman") or 0),
                invoices=int(preview.get("pending_invoices_toman") or 0),
            ),
            reply_markup=keyboards.reseller_attach_confirm_kb(reseller_id, admin_id),
        )
        # Bind the confirmation to this exact prompt so old buttons cannot
        # approve a later transfer with the same IDs.
        await state.update_data(
            rs_attach_reseller_id=reseller_id,
            rs_attach_admin_id=admin_id,
            rs_attach_prompt_id=prompt.message_id,
        )
        return
    try:
        member = await reseller.attach(reseller_id, admin_id, by=call.from_user.id)
    except ResellerError as exc:
        await call.message.answer(_failure(exc))
        return
    owner = reseller.get_active(reseller_id)
    await call.message.answer(texts.RS_ATTACHED.format(
        member=html.escape(member["username"]), username=html.escape(owner["username"]) if owner else ""))
    await _show_members(call, reseller_id)


@router.callback_query(F.data.startswith("rsl_attok:"))
async def attach_member_confirm(call: CallbackQuery, state: FSMContext) -> None:
    _, raw_reseller_id, raw_admin_id = call.data.split(":")
    reseller_id, admin_id = int(raw_reseller_id), int(raw_admin_id)
    data = await state.get_data()
    if (data.get("rs_attach_reseller_id") != reseller_id
            or data.get("rs_attach_admin_id") != admin_id
            or data.get("rs_attach_prompt_id") != getattr(call.message, "message_id", None)):
        await call.answer(texts.STALE_ACTION, show_alert=True)
        return
    try:
        preview = reseller.preview_attach(reseller_id, admin_id)
    except ResellerError as exc:
        await state.clear()
        await call.answer(texts.STALE_ACTION, show_alert=True)
        await call.message.answer(_failure(exc))
        return
    if not preview.get("can_attach") or not preview.get("weekly_mode"):
        await state.clear()
        await call.answer(texts.STALE_ACTION, show_alert=True)
        return
    await call.answer()
    try:
        member = await reseller.attach(
            reseller_id, admin_id, by=call.from_user.id, confirm_transfer=True
        )
    except ResellerError as exc:
        await state.clear()
        await call.message.answer(_failure(exc))
        return
    await state.clear()
    owner = reseller.get_active(reseller_id)
    await call.message.edit_text(texts.RS_ATTACHED.format(
        member=html.escape(member["username"]),
        username=html.escape(owner["username"] if owner else ""),
    ))


@router.callback_query(F.data.startswith("rsl_attno:"))
async def attach_member_cancel(call: CallbackQuery, state: FSMContext) -> None:
    _, raw_reseller_id, raw_admin_id = call.data.split(":")
    data = await state.get_data()
    if (data.get("rs_attach_reseller_id") != int(raw_reseller_id)
            or data.get("rs_attach_admin_id") != int(raw_admin_id)
            or data.get("rs_attach_prompt_id") != getattr(call.message, "message_id", None)):
        await call.answer(texts.STALE_ACTION, show_alert=True)
        return
    await state.clear()
    await call.answer()
    await call.message.edit_text(texts.RS_CANCELLED)


# panels ---------------------------------------------------------------------------


@router.callback_query(F.data.startswith("rsl_pan:"))
async def panels_screen(call: CallbackQuery, state: FSMContext) -> None:
    reseller_id = int(call.data.split(":", 1)[1])
    row = reseller.get_active(reseller_id)
    if row is None:
        await call.answer(texts.RS_GONE, show_alert=True)
        return
    await call.answer()
    choices = _marzban_panels()
    selected = [n for n in reseller.allowed_panels(reseller_id) if n in choices]
    await state.update_data(rsm_id=reseller_id, rsm_choices=choices, rsm_selected=selected)
    await state.set_state(ResellerManage.panels)
    await _edit(
        call.message, texts.RS_PICK_PANELS.format(username=html.escape(row["username"])),
        reply_markup=keyboards.reseller_panels_kb(choices, selected, "rsm_tog", "rsm_ok"),
    )


@router.callback_query(F.data.startswith("rsm_tog:"), ResellerManage.panels)
async def panels_toggle(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    choices, selected = data.get("rsm_choices") or [], list(data.get("rsm_selected") or [])
    index = int(call.data.split(":", 1)[1])
    if index >= len(choices):
        await call.answer(texts.PANEL_CHOICE_EXPIRED, show_alert=True)
        return
    name = choices[index]
    selected = [n for n in selected if n != name] if name in selected else selected + [name]
    await state.update_data(rsm_selected=selected)
    await call.answer()
    try:
        await call.message.edit_reply_markup(
            reply_markup=keyboards.reseller_panels_kb(choices, selected, "rsm_tog", "rsm_ok")
        )
    except Exception:
        pass


@router.callback_query(F.data == "rsm_ok", ResellerManage.panels)
async def panels_save(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    if not data.get("rsm_selected"):
        await call.answer(texts.RS_PANELS_NONE, show_alert=True)
        return
    await call.answer()
    await state.clear()
    try:
        chosen = reseller.set_panels(data["rsm_id"], data["rsm_selected"])
    except ResellerError as exc:
        await call.message.answer(_failure(exc))
        return
    row = reseller.get_active(data["rsm_id"])
    await call.message.answer(texts.RS_PANELS_SAVED.format(
        username=html.escape(row["username"]) if row else "", panels=html.escape(", ".join(chosen))))
    await _show_detail(call, data["rsm_id"])


# bot token ------------------------------------------------------------------------


@router.callback_query(F.data.startswith("rsl_tok:"))
async def token_screen(call: CallbackQuery, state: FSMContext) -> None:
    reseller_id = int(call.data.split(":", 1)[1])
    if reseller.get_active(reseller_id) is None:
        await call.answer(texts.RS_GONE, show_alert=True)
        return
    if reseller.parent_of(reseller_id) is not None:
        # A reseller under another never runs a bot: the button is not shown
        # either, but a stale keyboard can still name it.
        await call.answer(texts.RS_ONLY_LEVEL_ONE_BOT, show_alert=True)
        return
    await call.answer()
    await state.update_data(rsm_id=reseller_id)
    await state.set_state(ResellerManage.token)
    await call.message.answer(texts.RS_ASK_TOKEN, reply_markup=keyboards.cancel_kb())


@router.message(ResellerManage.token, ~F.text.in_(ALL_MENU_TEXTS))
async def token_received(message: Message, state: FSMContext) -> None:
    reseller_id = (await state.get_data()).get("rsm_id")
    token = (message.text or "").strip()
    try:
        await message.delete()
    except Exception:
        pass
    username = await _checked_token(message, token, reseller_id)
    if username is None:
        return
    await state.clear()
    try:
        reseller.set_bot(reseller_id, token, username)
    except ResellerError as exc:
        await message.answer(_failure(exc), reply_markup=superadmin_kb(message.from_user.id))
        return
    await reseller_runtime.apply(reseller_id)
    row = reseller.get_active(reseller_id)
    await message.answer(
        texts.RS_TOKEN_SAVED.format(username=html.escape(row["username"]) if row else "", bot=html.escape(username)),
        reply_markup=superadmin_kb(message.from_user.id),
    )


@router.callback_query(F.data.startswith("rsl_rmbot:"))
async def remove_bot(call: CallbackQuery) -> None:
    reseller_id = int(call.data.split(":", 1)[1])
    try:
        reseller.set_bot(reseller_id, None, None)
    except ResellerError:
        await call.answer(texts.RS_GONE, show_alert=True)
        return
    await reseller_runtime.apply(reseller_id)
    await call.answer()
    row = reseller.get_active(reseller_id)
    await call.message.answer(texts.RS_BOT_REMOVED.format(username=html.escape(row["username"]) if row else ""))
    await _show_detail(call, reseller_id)


# revoke ---------------------------------------------------------------------------


@router.callback_query(F.data.startswith("rsl_rev:"))
async def revoke_ask(call: CallbackQuery) -> None:
    await call.answer()
    reseller_id = int(call.data.split(":", 1)[1])
    row = reseller.get_active(reseller_id)
    if row is None:
        await _edit(call.message, texts.RS_GONE)
        return
    await _edit(
        call.message,
        texts.RS_REVOKE_CONFIRM.format(username=html.escape(row["username"]), count=len(reseller.members(reseller_id))),
        reply_markup=keyboards.reseller_revoke_kb(reseller_id),
    )


@router.callback_query(F.data.startswith("rsl_revok:"))
async def revoke_do(call: CallbackQuery) -> None:
    await call.answer()
    reseller_id = int(call.data.split(":", 1)[1])
    row = reseller.get_active(reseller_id)
    await _edit(call.message, texts.RS_WORKING)  # buttons gone: no double tap
    try:
        detached = await reseller.revoke(reseller_id)
    except ResellerError as exc:
        await _edit(call.message, _failure(exc))
        return
    await _edit(call.message, texts.RS_REVOKED.format(
        username=html.escape(row["username"]) if row else "", count=len(detached)))
