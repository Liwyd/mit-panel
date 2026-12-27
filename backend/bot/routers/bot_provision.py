"""Building a mit-seller bot from the panel.

Three things live here:

* after a reseller panel is created, the superadmin is asked whether they want
  a Telegram bot for it too, and if so the bot is installed on the mit-seller
  server and handed over;
* the same flow is reachable for an admin that already exists;
* a buyer who bought a panel can ask for a bot of their own. That one only
  records the request and tells the superadmin — the token and the domain are
  theirs to supply, because the bot runs on infrastructure they control.

Every one of these ends in an HTTP call to the mit-seller server's
provisioning API: the panel runs in a container with no shell and no SSH, so
asking is the only thing it can do.
"""

from __future__ import annotations

import html
import re
import socket

import httpx
from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from backend.bot import bot_requests, db, keyboards, reseller, texts
from backend.bot.config import bot_config as settings
from backend.bot.filters import SuperadminFilter
from backend.bot.nav import ALL_MENU_TEXTS, menu_kb_for, remember_section, superadmin_kb
from backend.bot.states import CreateBot, CreateBotPickAdmin
from backend.db import crud
from backend.db.engin import sessionLocal
from backend.utils import bot_removal, mitseller
from backend.utils.logger import logger
from backend.utils.settings_store import get_settings

router = Router(name="bot_provision")

# A BotFather token: a numeric id, a colon, then the secret. The mit-seller
# server validates this again — this only catches a typo before a minute of
# certbot is spent on it.
TOKEN_RE = re.compile(r"^\d{3,20}:[A-Za-z0-9_-]{30,}$")
# A hostname: no scheme, no path, no port, nothing a shell would notice.
DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$"
)
IPV4_RE = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")
TELEGRAM_API = "https://api.telegram.org"
# The bot's management code. These are exactly the characters and the length
# the mit-seller server accepts, so a code that passes here is a code the
# server will not refuse: it ends up in the bot's config, and the bot asks
# for it word for word when someone opens its panel section.
SECRET_RE = re.compile(r"^[A-Za-z0-9._@%+=:,/-]{8,128}$")


def _mit_panel_base() -> str:
    """The address the bots use to reach this panel.

    It is the panel's own setting, not a guess: a bot on another server has
    to reach the panel over the very address the reseller opens in their
    browser, or their traffic would be counted somewhere else.
    """
    return (get_settings().get("bot_panel_link_url") or "").strip().rstrip("/")


def _admin_row(admin_id: int):
    """The panel admin with that row id, or None."""
    if not admin_id:
        return None
    with sessionLocal() as session:
        return crud.get_admin_by_id(session, admin_id)


def _is_superadmin(user_id: int) -> bool:
    return user_id in settings.superadmin_id_list


# ---------------------------------------------------------------- starting


async def ask_token(
    message: Message,
    state: FSMContext,
    admin_id: int,
    admin_username: str,
    admin_telegram_id: int | None = None,
    request_id: int | None = None,
) -> None:
    """Ask for the BotFather token, remembering who this bot is for."""
    data: dict = {"bot_admin_id": admin_id, "bot_admin_username": admin_username}
    if admin_telegram_id:
        # The Telegram id of the person this bot is for: they are made an
        # admin of it after the install. `bot_admin_id` is this panel's own
        # row id — the mit-seller server would write that number into the bot
        # as its admin, and it would belong to nobody.
        data["bot_admin_telegram_id"] = admin_telegram_id
    if request_id is not None:
        data["bot_request_id"] = request_id
    await state.set_data(data)
    await state.set_state(CreateBot.token)
    await message.answer(texts.ASK_BOT_TOKEN, reply_markup=keyboards.cancel_kb())


async def _continue_for_admin(message: Message, state: FSMContext, admin) -> None:
    """Go on towards the token for an existing admin.

    Their Telegram id is what makes them an admin of the bot once it is
    built. When their row has none it is asked for here instead of guessed:
    the superadmin knows it, and the person the bot is built for has to be
    able to use it.
    """
    if admin.telegram_id:
        await ask_token(message, state, admin.id, admin.username, admin.telegram_id)
        return
    await state.set_state(CreateBotPickAdmin.telegram_id)
    await state.set_data({"bot_admin_id": admin.id, "bot_admin_username": admin.username})
    await message.answer(
        texts.ASK_ADMIN_TELEGRAM_ID.format(username=admin.username),
        reply_markup=keyboards.cancel_kb(),
    )


@router.message(CreateBotPickAdmin.telegram_id, ~F.text.in_(ALL_MENU_TEXTS))
async def got_admin_telegram_id(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer(
            texts.ASK_ADMIN_TELEGRAM_ID_BAD, reply_markup=keyboards.cancel_kb()
        )
        return
    data = await state.get_data()
    await ask_token(
        message,
        state,
        int(data["bot_admin_id"]),
        data.get("bot_admin_username") or "",
        admin_telegram_id=int(raw),
    )


@router.message(F.text == texts.BTN_CREATE_BOT_FOR_ADMIN, SuperadminFilter())
async def start_pick_admin(message: Message, state: FSMContext) -> None:
    remember_section(message.from_user.id, "panels")
    if not mitseller.provision_configured():
        await message.answer(texts.BOT_NOT_CONFIGURED, reply_markup=superadmin_kb(message.from_user.id))
        return
    with sessionLocal() as session:
        admins = [a for a in crud.get_all_admins(session) if a.is_active]
    if not admins:
        await message.answer(texts.NO_ADMINS_FOR_BOT, reply_markup=superadmin_kb(message.from_user.id))
        return
    await state.set_state(CreateBotPickAdmin.admin)
    await message.answer(
        texts.ASK_PICK_ADMIN_FOR_BOT,
        reply_markup=keyboards.admin_picker_kb(admins, "bot_admin"),
    )


@router.callback_query(CreateBotPickAdmin.admin, F.data.startswith("bot_admin:"))
async def picked_admin(call: CallbackQuery, state: FSMContext) -> None:
    if not _is_superadmin(call.from_user.id):
        await call.answer()
        return
    admin_id = int(call.data.split(":", 1)[1])
    with sessionLocal() as session:
        admin = crud.get_admin_by_id(session, admin_id)
    if admin is None:
        await call.answer("این ساب‌ادمین دیگر وجود ندارد", show_alert=True)
        return
    await call.answer()
    await state.clear()
    await _continue_for_admin(call.message, state, admin)


@router.callback_query(F.data.startswith("bot_make:"))
async def make_bot_for_new_admin(call: CallbackQuery, state: FSMContext) -> None:
    """The «yes» after a new panel was created."""
    if not _is_superadmin(call.from_user.id):
        await call.answer()
        return
    admin_id = int(call.data.split(":", 1)[1])
    with sessionLocal() as session:
        admin = crud.get_admin_by_id(session, admin_id)
    if admin is None:
        await call.answer("این ساب‌ادمین دیگر وجود ندارد", show_alert=True)
        return
    await call.answer()
    await state.clear()
    await _continue_for_admin(call.message, state, admin)


@router.callback_query(F.data == "bot_skip")
async def skip_bot(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.answer("باشه")
    if _is_superadmin(call.from_user.id):
        await call.message.answer(
            texts.BOT_SKIPPED, reply_markup=superadmin_kb(call.from_user.id)
        )


# ---------------------------------------------------------------- collecting


@router.message(CreateBot.token, ~F.text.in_(ALL_MENU_TEXTS))
async def got_token(message: Message, state: FSMContext) -> None:
    token = (message.text or "").strip()
    username = ""
    if TOKEN_RE.match(token):
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=8.0)) as client:
                res = await client.get(f"{TELEGRAM_API}/bot{token}/getMe")
            username = str((res.json().get("result") or {}).get("username") or "")
        except (httpx.HTTPError, ValueError):
            username = ""
    if not username:
        await message.answer(texts.ASK_BOT_TOKEN_BAD, reply_markup=keyboards.cancel_kb())
        return
    await state.update_data(bot_token=token, bot_username=username)
    await state.set_state(CreateBot.secret)
    await message.answer(texts.ASK_BOT_SECRET, reply_markup=keyboards.cancel_kb())


@router.message(CreateBot.secret, ~F.text.in_(ALL_MENU_TEXTS))
async def got_bot_secret(message: Message, state: FSMContext, bot) -> None:
    """The code that gates the bot's panel management.

    The superadmin picks it: it is written into the bot's config, and the bot
    asks for it word for word before it opens the panel section. The panel
    accepts exactly the characters the bot server accepts, so a code that
    passes here cannot be refused over there.
    """
    secret = (message.text or "").strip()
    if not SECRET_RE.match(secret):
        await message.answer(texts.ASK_BOT_SECRET_BAD, reply_markup=keyboards.cancel_kb())
        return
    await state.update_data(bot_mit_secret=secret)
    await state.set_state(CreateBot.domain)
    await message.answer(texts.ASK_BOT_DOMAIN, reply_markup=keyboards.cancel_kb())


def _domain_points_here(domain: str) -> bool:
    """Does the domain resolve to the mit-seller server?

    A wrong answer costs a minute of certbot and a confusing failure, so it is
    worth asking before anything is installed. An address setting is compared
    exactly; a hostname is compared against whatever it resolves to.
    """
    server = (get_settings().get("mitseller_server") or "").strip()
    try:
        answers = {item[4][0] for item in socket.getaddrinfo(domain, 443, proto=socket.IPPROTO_TCP)}
    except OSError:
        return False
    if not answers:
        return False
    if not server or server == "localhost":
        return True
    if IPV4_RE.fullmatch(server):
        return server in answers
    try:
        targets = {item[4][0] for item in socket.getaddrinfo(server, 443, proto=socket.IPPROTO_TCP)}
    except OSError:
        return True  # cannot tell; let the server itself refuse
    return bool(answers & targets)


@router.message(CreateBot.domain, ~F.text.in_(ALL_MENU_TEXTS))
async def got_domain(message: Message, state: FSMContext, bot) -> None:
    domain = (message.text or "").strip().lower().rstrip(".")
    if not DOMAIN_RE.match(domain) or "--" in domain:
        await message.answer(texts.ASK_BOT_DOMAIN_BAD, reply_markup=keyboards.cancel_kb())
        return
    if not _domain_points_here(domain):
        await message.answer(
            texts.BOT_NO_DNS.format(domain=domain), reply_markup=keyboards.cancel_kb()
        )
        return

    await state.update_data(bot_domain=domain)
    await _start_install(message, state, bot)


async def _start_install(message: Message, state: FSMContext, bot) -> None:
    """Install the bot, once the server has everything it needs.

    The reseller's panel password is settled first: the bot signs in to their
    own mit-panel, and a bot that cannot sign in carries a dead panel.
    """
    data = await state.get_data()
    if not data.get("panel_cred_checked"):
        if not await _settle_panel_password(message, state):
            return  # the superadmin has been asked; the flow continues there
        data = await state.get_data()
    await state.clear()
    await message.answer(texts.BOT_INSTALLING, reply_markup=superadmin_kb(message.from_user.id))
    await _install(
        message,
        bot,
        domain=str(data.get("bot_domain") or ""),
        token=str(data.get("bot_token") or ""),
        mit_secret=str(data.get("bot_mit_secret") or ""),
        admin_id=int(data.get("bot_admin_id") or 0),
        owner_telegram_id=int(data.get("bot_admin_telegram_id") or 0),
        request_id=data.get("bot_request_id"),
        panel_cred=data.get("panel_cred"),
    )


async def _settle_panel_password(message: Message, state: FSMContext) -> bool:
    """Work out how the bot will sign in to the reseller's own mit-panel.

    The reseller's panel password is normally the very same string as their
    Marzban password, and the panel keeps that one. When the mit-panel refuses
    it, the superadmin is asked for the real one instead: a bot that cannot
    sign in would carry a panel that never works.

    Returns False when the superadmin has just been asked, so the flow waits.
    """
    data = await state.get_data()
    admin = _admin_row(int(data.get("bot_admin_id") or 0))
    if admin is None or not admin.panel or not admin.marzban_password:
        await state.update_data(panel_cred_checked=True)
        return True
    base = _mit_panel_base()
    if not base:
        await state.update_data(panel_cred_checked=True)
        return True
    ok = await mitseller.verify_panel_login(base, admin.username, admin.marzban_password)
    if ok is not False:
        # True, or the panel could not be reached: this is the best credential
        # the panel has, and the bot itself will complain if it is wrong.
        await state.update_data(
            panel_cred_checked=True,
            panel_cred={"user": admin.username, "pass": admin.marzban_password},
        )
        return True
    await state.set_state(CreateBot.panel_password)
    await message.answer(
        texts.ASK_BOT_PANEL_PASSWORD.format(username=admin.username),
        reply_markup=keyboards.cancel_kb(),
    )
    return False


@router.message(CreateBot.panel_password, ~F.text.in_(ALL_MENU_TEXTS))
async def got_panel_password(message: Message, state: FSMContext, bot) -> None:
    password = (message.text or "").strip()
    if not password or len(password) > 128:
        await message.answer(texts.ASK_BOT_PANEL_PASSWORD_BAD, reply_markup=keyboards.cancel_kb())
        return
    data = await state.get_data()
    admin = _admin_row(int(data.get("bot_admin_id") or 0))
    if admin is None:
        await state.update_data(panel_cred_checked=True)
        await _start_install(message, state, bot)
        return
    ok = await mitseller.verify_panel_login(_mit_panel_base(), admin.username, password)
    if ok is False:
        await message.answer(texts.ASK_BOT_PANEL_PASSWORD_BAD, reply_markup=keyboards.cancel_kb())
        return
    await state.update_data(
        panel_cred_checked=True,
        panel_cred={"user": admin.username, "pass": password},
    )
    await _start_install(message, state, bot)


# ---------------------------------------------------------------- installing


async def _push_plain_panel(
    url: str, owner_key: str, admin, panel_url: str, panel_name: str | None = None
) -> str:
    """Put the reseller's Marzban into the bot as a plain panel.

    This is the fallback for when the mit-panel row cannot be made: the bot
    then sells straight from the Marzban, which is what it did before, and
    the superadmin is told that the mit-panel is missing.
    """
    try:
        await mitseller.push_vip_panel(
            bot_url=url,
            owner_key=owner_key,
            username=admin.username,
            password=admin.marzban_password,
            panel_url=panel_url,
            name=panel_name or mitseller.VIP_PANEL_NAME,
        )
        return texts.BOT_PLAIN_PANEL_ADDED.format(
            name=panel_name or mitseller.VIP_PANEL_NAME, username=admin.username
        )
    except mitseller.MitSellerError as exc:
        logger.warning(f"VIP panel not pushed to {url}: {exc}")
        return texts.BOT_PANEL_FAILED.format(error=exc)


async def _push_owned_panels(
    *, url: str, owner_key: str, admins: list, panel_rows: dict, mit_base: str,
    first_panel_cred: dict | None,
) -> str:
    """Install every panel belonging to the selected Telegram account.

    The first admin keeps the historical panel name and default product binding.
    Later panels receive stable numbered names, without rewriting product
    locations that already target a panel.
    """
    ordered = list(admins)
    notes: list[str] = []
    first_name = mitseller.MIT_PANEL_NAME
    successful_index = 0
    for index, owned_admin in enumerate(ordered, start=1):
        panel = panel_rows.get(owned_admin.panel)
        if panel is None or not owned_admin.marzban_password:
            notes.append(
                texts.BOT_PANEL_CREDENTIALS_MISSING.format(
                    panel_number=index, username=owned_admin.username
                )
            )
            continue
        successful_index += 1
        panel_name = (
            first_name if successful_index == 1 else f"{first_name} {successful_index}"
        )
        target_panel_name = (
            panel_name
            if mit_base
            else mitseller.VIP_PANEL_NAME
            if successful_index == 1
            else f"{mitseller.VIP_PANEL_NAME} {successful_index}"
        )
        credential = (
            first_panel_cred
            if first_panel_cred
            and str(first_panel_cred.get("user") or "") == owned_admin.username
            else {"user": owned_admin.username, "pass": owned_admin.marzban_password}
        )
        try:
            if mit_base:
                await mitseller.push_mit_panel(
                    bot_url=url,
                    owner_key=owner_key,
                    name=panel_name,
                    panel_url=mit_base,
                    panel_user=str(credential.get("user") or owned_admin.username),
                    panel_password=str(credential.get("pass") or owned_admin.marzban_password),
                    marzban_url=panel.url,
                    marzban_user=owned_admin.username,
                    marzban_password=owned_admin.marzban_password,
                )
            else:
                await mitseller.push_vip_panel(
                    bot_url=url,
                    owner_key=owner_key,
                    username=owned_admin.username,
                    password=owned_admin.marzban_password,
                    panel_url=panel.url,
                    name=target_panel_name,
                )
            notes.append(
                (
                    texts.BOT_MIT_PANEL_ADDED.format(
                        name=target_panel_name, username=owned_admin.username
                    )
                    if mit_base
                    else texts.BOT_PLAIN_PANEL_ADDED.format(
                        name=target_panel_name, username=owned_admin.username
                    )
                )
            )
        except mitseller.MitSellerError as exc:
            logger.warning(
                "mit panel %s not pushed to %s: %s", panel_name, url, exc
            )
            fallback_name = (
                mitseller.VIP_PANEL_NAME
                if successful_index == 1
                else f"{mitseller.VIP_PANEL_NAME} {successful_index}"
            )
            notes.append(
                await _push_plain_panel(
                    url, owner_key, owned_admin, panel.url, panel_name=fallback_name
                )
            )
            target_panel_name = fallback_name
        if successful_index == 1:
            try:
                bound = await mitseller.bind_products_to_panel(
                    bot_url=url, owner_key=owner_key, panel_name=target_panel_name
                )
                if bound:
                    notes.append(texts.BOT_PRODUCTS_BOUND.format(count=bound))
            except Exception as exc:
                logger.warning("Could not bind default products to %s: %s", target_panel_name, exc)
                notes.append(texts.BOT_PRODUCTS_BIND_FAILED.format(name=target_panel_name))
    return "\n".join(note for note in notes if note)


async def _install(
    message: Message,
    bot,
    *,
    domain: str,
    token: str,
    mit_secret: str = "",
    admin_id: int,
    owner_telegram_id: int = 0,
    request_id: int | None = None,
    panel_cred: dict | None = None,
) -> None:
    admin = None
    panel_url = ""
    owned_admins = []
    if admin_id:
        with sessionLocal() as session:
            admin = crud.get_admin_by_id(session, admin_id)
            if admin is not None and admin.telegram_id:
                owned_admins = crud.get_admins_by_telegram_id(session, admin.telegram_id)
            elif admin is not None:
                owned_admins = [admin]
            # The Marzban address this reseller sells from, by panel name.
            panel_rows = {p.name: p for p in crud.get_all_panels(session)}
            if admin is not None and admin.panel:
                panel = panel_rows.get(admin.panel)
                panel_url = panel.url if panel else ""

    # The bot's main admin is the superadmin who asked for it — that is the
    # one id the bot's API refuses to remove, and nothing gets built without a
    # superadmin. Whoever the bot is *for* (the admin picked for it, the buyer
    # behind a request) is added as an ordinary admin right after, so that
    # access can be granted or taken back later without touching the server.
    # `admin_id` is this panel's row id, not a Telegram id: written into the
    # bot it would be an admin of nobody.
    owner_id = int(message.from_user.id)
    for_admin_id = owner_telegram_id or (
        int(admin.telegram_id) if admin is not None and admin.telegram_id else 0
    )

    try:
        result = await mitseller.provision_bot(
            token=token,
            domain=domain,
            admin_id=owner_id,
            mit_secret=mit_secret,
            cert_email=(get_settings().get("mitseller_cert_email") or "").strip(),
        )
    except mitseller.MitSellerError as exc:
        await message.answer(
            texts.BOT_INSTALL_FAILED.format(error=exc),
            reply_markup=superadmin_kb(message.from_user.id),
        )
        return

    url = str(result.get("url") or f"https://{domain}")
    owner_key = str(result.get("owner_key") or "")
    manager_key = str(result.get("manager_key") or "")
    # The code the bot will ask for: the one the superadmin chose, which the
    # server echoes back unchanged.
    bot_secret = str(result.get("mit_secret") or mit_secret)
    bot_username = str(result.get("bot_username") or "")
    bot_link = f"https://t.me/{bot_username}" if bot_username else url

    # Record it here so it shows up under Bot → اتصال ربات‌ها. install.sh asks
    # the panel to do this too, but a failure there must not lose the bot.
    assigned_to = str(result.get("assigned_to") or "")
    if not result.get("registered"):
        _record_bot(url, owner_key, manager_key, bot_username, admin.id if admin else None)

    # The person the bot was built for gets their own admin on it, once the
    # install is done: the main admin is fixed in the bot's config, and only
    # the ones after them can be added or removed over the API.
    admin_note = ""
    if for_admin_id and for_admin_id != owner_id:
        try:
            await mitseller.add_bot_admin(bot_url=url, owner_key=owner_key, admin_id=for_admin_id)
            admin_note = texts.BOT_ADMIN_ADDED.format(admin_id=for_admin_id)
        except mitseller.MitSellerError as exc:
            admin_note = texts.BOT_ADMIN_FAILED.format(error=exc)
            logger.warning(f"admin {for_admin_id} not added to {url}: {exc}")

    panel_note = ""
    if admin is not None and any(
        row.marzban_password and panel_rows.get(row.panel) for row in owned_admins
    ):
        # The bot's own panel list gets the reseller's mit-panel — their panel
        # and the Marzban behind it — so that after the install there is
        # nothing left to add by hand.
        cred = panel_cred or (
            {"user": admin.username, "pass": admin.marzban_password}
            if admin.marzban_password
            else None
        )
        mit_base = _mit_panel_base()
        panel_note = await _push_owned_panels(
            url=url,
            owner_key=owner_key,
            admins=owned_admins or [admin],
            panel_rows=panel_rows,
            mit_base=mit_base,
            first_panel_cred=cred,
        )
    elif admin is not None:
        panel_note = texts.BOT_NO_PANEL_PASSWORD.format(username=admin.username)

    if request_id:
        db.mark_bot_request_reviewed(
            int(request_id), "approved", message.from_user.id, admin_id=admin.id if admin else None
        )

    await message.answer(
        texts.BOT_DONE_SUPERADMIN.format(
            bot_username=bot_username or "—",
            bot_link=bot_link,
            url=url,
            n=result.get("n", "?"),
            admin_id=owner_id,
            mit_secret=bot_secret,
            owner_key=owner_key,
            manager_key=manager_key,
        ),
        reply_markup=superadmin_kb(message.from_user.id),
    )
    if admin_note:
        await message.answer(admin_note, reply_markup=superadmin_kb(message.from_user.id))
    if panel_note:
        await message.answer(panel_note, reply_markup=superadmin_kb(message.from_user.id))
    if assigned_to:
        await message.answer(
            texts.BOT_REGISTERED_AS.format(assigned_to=assigned_to),
            reply_markup=superadmin_kb(message.from_user.id),
        )

    # The reseller gets the bot separately from the panel — and never the
    # management code. The code opens the bot's panel section and belongs to
    # the superadmin: they hand it over how they normally do. A code here
    # would let the reseller re-point their bot's panels (the leak of
    # 2026-11), so the DM carries only the bot and how to open it.
    if admin is not None and admin.telegram_id:
        try:
            await bot.send_message(
                int(admin.telegram_id),
                texts.BOT_DONE_ADMIN.format(
                    bot_link=bot_link,
                    bot_username=bot_username or "—",
                ),
            )
        except Exception:
            pass


def _record_bot(url: str, owner_key: str, manager_key: str, bot_username: str, admin_id: int | None) -> None:
    with sessionLocal() as session:
        existing = next((b for b in crud.get_all_bots(session) if b.url == url), None)
        if existing:
            crud.update_bot(
                session,
                existing,
                owner_key=owner_key,
                manager_key=manager_key,
                bot_username=bot_username or existing.bot_username,
                admin_id=admin_id if admin_id else existing.admin_id,
            )
            return
        crud.add_bot(
            session,
            name=f"@{bot_username}" if bot_username else url,
            url=url,
            owner_key=owner_key,
            manager_key=manager_key,
            admin_id=admin_id,
            bot_username=bot_username,
            is_active=True,
        )


# ---------------------------------------------------------------- R3: a buyer asking


@router.message(F.text == texts.BTN_REQUEST_BOT)
async def request_bot(message: Message) -> None:
    """A buyer asking for a bot. Records it and tells the superadmin; nothing
    is provisioned without a token and a domain, and only the superadmin has
    those."""
    user_id = message.from_user.id
    if _is_superadmin(user_id):
        await message.answer(texts.BOT_REQUEST_AS_SUPERADMIN, reply_markup=superadmin_kb(user_id))
        return
    if db.get_pending_bot_request(user_id):
        await message.answer(texts.BOT_REQUEST_PENDING, reply_markup=await menu_kb_for(user_id))
        return
    # A reseller's member asks their reseller first; only an approved request
    # reaches the superadmin (stage 'superadmin'). Anyone else goes straight on
    # as ever. If the lookup itself fails, the request takes today's route.
    owner = _reseller_of_requester(user_id)
    if owner is not None and await _ask_reseller_first(message, owner):
        return
    db.create_bot_request(user_id, message.from_user.username)
    await message.answer(texts.BOT_REQUEST_RECEIVED, reply_markup=await menu_kb_for(user_id))
    name = message.from_user.full_name or message.from_user.username or str(user_id)
    await bot_requests.notify_superadmins(user_id, name, bot=message.bot)


def _reseller_of_requester(telegram_id: int) -> dict | None:
    try:
        return reseller.reseller_of_telegram(telegram_id)
    except Exception:
        logger.exception("could not tell whether %s is a reseller's member", telegram_id)
        return None


async def _ask_reseller_first(message: Message, owner: dict) -> bool:
    """File a member's request for their reseller. False means it could not be
    filed that way, and the caller sends it to the superadmin as before."""
    user = message.from_user
    try:
        request_id = await bot_requests.submit_member_request(
            owner, user.id, user.username, user.full_name, main=message.bot
        )
    except Exception:
        logger.exception("could not file the request of %s for reseller %s", user.id, owner.get("admin_id"))
        # A notification failure can happen after the request row is safely
        # stored. Preserve that request for the reseller instead of opening a
        # duplicate superadmin request on the fallback path.
        pending = db.get_pending_bot_request(user.id)
        if (
            pending
            and pending.get("stage") == bot_requests.STAGE_RESELLER
            and pending.get("reseller_id") == owner.get("admin_id")
        ):
            brand = html.escape(str(owner.get("brand_name") or owner.get("username") or ""))
            await message.answer(
                texts.RB_BOTREQ_SENT.format(brand=brand), reply_markup=await menu_kb_for(user.id)
            )
            return True
        return False
    if request_id is None:  # one is already open (cannot happen: checked above)
        await message.answer(texts.BOT_REQUEST_PENDING, reply_markup=await menu_kb_for(user.id))
        return True
    brand = html.escape(str(owner.get("brand_name") or owner.get("username") or ""))
    await message.answer(texts.RB_BOTREQ_SENT.format(brand=brand), reply_markup=await menu_kb_for(user.id))
    return True


@router.message(F.text == texts.BTN_BOT_REQUESTS, SuperadminFilter())
async def list_bot_requests(message: Message) -> None:
    remember_section(message.from_user.id, "panels")
    requests = db.list_pending_bot_requests()
    if not requests:
        await message.answer(texts.NO_BOT_REQUESTS, reply_markup=superadmin_kb(message.from_user.id))
        return
    await message.answer(
        texts.ASK_PICK_BOT_REQUEST, reply_markup=keyboards.bot_requests_kb(requests)
    )


@router.callback_query(F.data.startswith("bot_req:"))
async def open_bot_request(call: CallbackQuery, state: FSMContext) -> None:
    if not _is_superadmin(call.from_user.id):
        await call.answer()
        return
    request_id = int(call.data.split(":", 1)[1])
    req = db.get_bot_request(request_id)
    # A request still waiting for its reseller is not the superadmin's yet.
    if req is None or req.get("status") != "pending" or (req.get("stage") or "superadmin") != "superadmin":
        await call.answer(texts.NO_BOT_REQUEST, show_alert=True)
        return
    await call.answer()
    # The person asking is not always a plain buyer: a sub-admin of this panel
    # can ask for a bot too, and theirs has to come out the way one built from
    # their own row does — with their panel pushed into it and their row
    # recorded as its owner. `bot_admin_id` is this panel's *row* id; put a
    # Telegram id there and it resolves to no row at all, so the install finds
    # no admin and silently builds a bot with an empty panel list and nobody
    # as its owner. A buyer has no row: their bot is built for their own
    # Telegram id, and there is nothing to push into it.
    telegram_id = int(req["telegram_id"])
    with sessionLocal() as session:
        requester = crud.get_admin_by_telegram_id(session, telegram_id)
    await ask_token(
        call.message,
        state,
        requester.id if requester is not None else 0,
        requester.username if requester is not None else (req.get("username") or ""),
        admin_telegram_id=telegram_id,
        request_id=request_id,
    )


# ---------------------------------------------------------------- deleting a bot for good


@router.message(F.text == texts.BTN_DELETE_BOT, SuperadminFilter())
async def start_delete_bot(message: Message, state: FSMContext) -> None:
    remember_section(message.from_user.id, "panels")
    await state.clear()
    if not mitseller.provision_configured():
        await message.answer(texts.BOT_NOT_CONFIGURED, reply_markup=superadmin_kb(message.from_user.id))
        return
    with sessionLocal() as session:
        bots = crud.get_all_bots(session)
    if not bots:
        await message.answer(texts.NO_BOTS_TO_DELETE, reply_markup=superadmin_kb(message.from_user.id))
        return
    await message.answer(texts.ASK_PICK_BOT_TO_DELETE, reply_markup=keyboards.bots_to_delete_kb(bots))


@router.callback_query(F.data.startswith("botdel:"))
async def pick_bot_to_delete(call: CallbackQuery) -> None:
    if not _is_superadmin(call.from_user.id):
        await call.answer()
        return
    bot_id = int(call.data.split(":", 1)[1])
    with sessionLocal() as session:
        row = crud.get_bot_by_id(session, bot_id)
        name = row.name if row else ""
        url = row.url if row else ""
    if not name:
        await call.answer(texts.DELETE_BOT_GONE, show_alert=True)
        return
    await call.answer()
    await call.message.edit_text(
        texts.CONFIRM_DELETE_BOT.format(name=html.escape(name), domain=bot_removal.bot_domain(url) or url),
        reply_markup=keyboards.confirm_delete_bot_kb(bot_id),
    )


@router.callback_query(F.data == "botdel_no")
async def cancel_delete_bot(call: CallbackQuery) -> None:
    await call.answer()
    await call.message.edit_text(texts.DELETE_BOT_CANCELLED)


@router.callback_query(F.data.startswith("botdelok:"))
async def confirm_delete_bot(call: CallbackQuery) -> None:
    if not _is_superadmin(call.from_user.id):
        await call.answer()
        return
    _, raw_id, raw_backup = call.data.split(":", 2)
    bot_id, final_backup = int(raw_id), raw_backup == "1"
    with sessionLocal() as session:
        row = crud.get_bot_by_id(session, bot_id)
        name = row.name if row else ""
    if not name:
        await call.answer(texts.DELETE_BOT_GONE, show_alert=True)
        return
    await call.answer()
    # The buttons go at once: a second tap would ask the server to remove a
    # bot that is already half gone.
    await call.message.edit_text(texts.DELETE_BOT_RUNNING.format(name=html.escape(name)))
    try:
        removed = await bot_removal.remove_bot_completely(bot_id, final_backup=final_backup)
    except bot_removal.BotRemovalError as exc:
        await call.message.edit_text(texts.DELETE_BOT_FAILED.format(name=html.escape(name), error=html.escape(str(exc))[:3000]))
        return
    await call.message.edit_text(
        texts.DELETE_BOT_DONE.format(name=html.escape(removed["name"]), domain=removed["domain"])
    )
