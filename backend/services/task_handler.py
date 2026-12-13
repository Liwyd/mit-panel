import asyncio
import functools
import json
import sqlite3
from requests import RequestException
from sqlalchemy.orm import Session
from fastapi import status
from fastapi.responses import JSONResponse

from .limit_handler import AdminLimiter
from .sanaei import AdminTaskService as SanaeiAdminTaskService
from .guard import AdminTaskService as GuardAdminTaskService
from .tx_ui import AdminTaskService as TxUIAdminTaskService
from .marzban import AdminTaskService as MarzbanAdminTaskService
from backend.schema.output import ResponseModel, ClientsOutput
from backend.schema._input import PanelInput, ClientInput, ClientUpdateInput
from backend.services.sanaei import APIService as sanaei_APIService
from backend.services.tx_ui import APIService as txui_APIService
from backend.services.marzban import APIService as marzban_APIService
from backend.services.guard import APIService as guard_APIService
from backend.db import crud
from backend.bot import consumption, customer_stats
from backend.bot import db as bot_db
from backend.bot.consumption_ledger import BillingDeferred
from backend.services.marzban.api import MarzbanAPIError
from backend.services.user_list_cache import (
    UserListKey,
    invalidate_admin_users,
    users_cache,
)
from backend.utils.logger import logger


def _refreshes_user_list(handler):
    """Drop the admin's cached Marzban user list once a mutation has run.

    Done on every outcome, not only on success: a create or delete that timed
    out may well have landed on the panel, and showing the pre-mutation list
    for another 15 seconds is worse than one extra fetch. The first argument
    of every wrapped handler is the admin's username.
    """

    @functools.wraps(handler)
    async def wrapper(admin_username, *args, **kwargs):
        try:
            return await handler(admin_username, *args, **kwargs)
        finally:
            invalidate_admin_users(admin_username)

    return wrapper


def _as_int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _on_hold_seconds_for_update(user: dict, update: ClientUpdateInput) -> int:
    """Validity, in seconds, to send when editing or toggling a Marzban user so
    that a user which has not connected yet stays «on hold»; 0 when the update
    is an ordinary one.

    Without this, an edit that keeps such a user enabled would send plain
    "active" with no expiry and make it unlimited. Two cases:
      * the user is on hold now: keep it there (a new length when the form
        sends one, the existing length otherwise);
      * the admin disabled it before it ever connected and now turns it back
        on: put it back on hold. Recognised by a stored hold length with no
        expiry, no traffic and no connection - a user that connected already
        has an expiry and is treated as an ordinary one.
    """
    if not update.enable:
        return 0
    status = str(user.get("status") or "").lower()
    stored = _as_int(user.get("on_hold_expire_duration"))
    if status == "on_hold":
        return update.on_hold_days * 86400 if update.on_hold_days else max(stored, 0)
    if (
        status == "disabled"
        and stored > 0
        and not update.expiry_time
        and not user.get("expire")
        and not user.get("online_at")
        and not _as_int(user.get("used_traffic"))
    ):
        return stored
    return 0


def _track_on_hold(panel_name: str, admin_username: str, username: str, data_limit) -> None:
    """Remember a user waiting for its first connection for the daily cleanup.
    Never raises: the user already exists on the panel and was charged."""
    try:
        bot_db.record_onhold_user(panel_name, username, admin_username, int(data_limit or 0))
    except Exception:
        logger.exception(f"Could not record on-hold user {username} of {admin_username}")


def _forget_pin(admin_username: str, username: str) -> None:
    """A deleted user's pin has nothing to point at; drop it best-effort."""
    try:
        bot_db.remove_pin(admin_username, username)
    except Exception:
        logger.warning(f"Could not drop the pin of deleted user {username}", exc_info=True)


async def _read_marzban_users(url: str, username: str, password: str) -> list[ClientsOutput]:
    """One admin's users as the dashboard shows them, straight from Marzban.

    Takes plain values rather than a DB session: the stale-while-revalidate
    refresh runs after the request that triggered it has closed its session.
    Marzban scopes the list to the admin whose token is used, so this needs
    no sudo credentials.
    """
    api = marzban_APIService(url=url, username=username, password=password)
    try:
        payload = await api.get_users()
        raw = payload.get("users") if isinstance(payload, dict) else payload
        if not isinstance(raw, list):
            # An error body must not be cached as "this admin has no users".
            raise MarzbanAPIError("Unexpected /api/users payload")
    except Exception as e:
        logger.error(f"Error retrieving users for admin {username}: {str(e)}")
        raise

    users = []
    for user in raw:
        expire_val = user.get("expire")
        # «On hold» is switched on: it only waits for the first connection to
        # start its validity, so it must not read as a disabled user.
        on_hold = user.get("status") == "on_hold"
        hold_seconds = _as_int(user.get("on_hold_expire_duration")) if on_hold else 0
        users.append(
            ClientsOutput(
                username=user.get("username"),
                status=user.get("status") in ("active", "on_hold"),
                is_online=False,
                online_at=user.get("online_at"),
                data_limit=user.get("data_limit") or 0,
                used_data=user.get("used_traffic") or 0,
                expiry_date_unix=expire_val * 1000 if expire_val else None,
                sub_id=user.get("subscription_url"),
                on_hold=on_hold,
                on_hold_days=-(-hold_seconds // 86400) if hold_seconds > 0 else None,
            )
        )
    return users


async def create_new_panel(db: Session, panel_input: PanelInput) -> bool:
    if panel_input.panel_type == "3x-ui":
        try:
            connection = await sanaei_APIService(
                panel_input.url, panel_input.token or ''
            ).test_connection()

            if not connection:
                logger.warning(
                    f"Panel validation failed: {panel_input.name} - missing required fields"
                )
                return False

            logger.info(f"Panel validated successfully: {panel_input.name}")
            return True
        except Exception as e:
            logger.error(f"Error connecting to panel {panel_input.url}: {str(e)}")
            return False

    elif panel_input.panel_type == "guard":
        try:
            connection = await guard_APIService(
                panel_input.url, panel_input.token or ''
            ).test_connection()

            if not connection:
                logger.warning(
                    f"Panel validation failed: {panel_input.name} - missing required fields"
                )
                return False

            logger.info(f"Panel validated successfully: {panel_input.name}")
            return True
        except Exception as e:
            logger.error(f"Error connecting to panel {panel_input.url}: {str(e)}")
            return False

    elif panel_input.panel_type == "marzban":
        try:
            connection = await marzban_APIService(
                panel_input.url, panel_input.username, panel_input.password
            ).test_connection()

            if not connection:
                logger.warning(
                    f"Panel validation failed: {panel_input.name} - unable to connect"
                )
                return False

            logger.info(f"Panel validated successfully: {panel_input.name}")
            return True
        except Exception as e:
            logger.error(f"Error connecting to panel {panel_input.url}: {str(e)}")
            return False

    elif panel_input.panel_type == "tx-ui":
        try:
            connection = await txui_APIService(
                panel_input.url, panel_input.username, panel_input.password
            ).test_connection()

            if connection is None or not connection:
                logger.warning(
                    f"Panel validation failed: {panel_input.name} - missing required fields"
                )
                return False

            logger.info(f"Panel validated successfully: {panel_input.name}")
            return True
        except Exception as e:
            logger.error(f"Error connecting to panel {panel_input.url}: {str(e)}")
            return False


async def update_a_panel(db: Session, panel_input: PanelInput) -> bool:
    if panel_input.panel_type == "3x-ui":
        try:
            connection = await sanaei_APIService(
                panel_input.url, panel_input.token or ''
            ).test_connection()

            if not connection:
                logger.warning(
                    f"Panel validation failed during update: {panel_input.name} - missing required fields"
                )
                return False

            logger.info(
                f"Panel validated successfully during update: {panel_input.name}"
            )
            return True
        except Exception as e:
            logger.error(
                f"Error connecting to panel {panel_input.url} during update: {str(e)}"
            )
            return False

    elif panel_input.panel_type == "guard":
        try:
            connection = await guard_APIService(
                panel_input.url, panel_input.token or ''
            ).test_connection()

            if not connection:
                logger.warning(
                    f"Panel validation failed during update: {panel_input.name} - missing required fields"
                )
                return False

            logger.info(
                f"Panel validated successfully during update: {panel_input.name}"
            )
            return True
        except Exception as e:
            logger.error(
                f"Error connecting to panel {panel_input.url} during update: {str(e)}"
            )
            return False

    elif panel_input.panel_type == "marzban":
        try:
            connection = await marzban_APIService(
                panel_input.url, panel_input.username, panel_input.password
            ).test_connection()

            if not connection:
                logger.warning(
                    f"Panel validation failed during update: {panel_input.name} - unable to connect"
                )
                return False

            logger.info(
                f"Panel validated successfully during update: {panel_input.name}"
            )
            return True
        except Exception as e:
            logger.error(
                f"Error connecting to panel {panel_input.url} during update: {str(e)}"
            )
            return False

    elif panel_input.panel_type == "tx-ui":
        try:
            connection = await txui_APIService(
                panel_input.url, panel_input.username, panel_input.password
            ).test_connection()

            if connection is None or not connection:
                logger.warning(
                    f"Panel validation failed during update: {panel_input.name} - missing required fields"
                )
                return False

            logger.info(
                f"Panel validated successfully during update: {panel_input.name}"
            )
            return True
        except Exception as e:
            logger.error(
                f"Error connecting to panel {panel_input.url} during update: {str(e)}"
            )
            return False


async def get_all_users_from_panel(
    admin_username: str, db: Session, *, admin=None, panel=None
) -> tuple[ResponseModel, list[ClientsOutput]]:
    """This function retrieves all users from the panel associated with the given admin.

    A caller that has already loaded the admin and its panel passes them in
    to spare the repeat lookups.
    """

    _admin = admin or crud.get_admin_by_username(db, admin_username)
    panel = panel or crud.get_panel_by_name(db, _admin.panel)

    if not panel:
        return (
            ResponseModel(
                success=False,
                message="Panel not found",
            ),
            [],
        )

    if panel.panel_type == "guard":
        admin_task = GuardAdminTaskService(admin_username=admin_username, db=db)
        _clients = await admin_task.get_all_users()

        if _clients is None:
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND,
                content={
                    "success": False,
                    "message": "No users found",
                },
            )
        clients = [] 

        for client in _clients:
            clients.append(
                ClientsOutput(
                    id=client.get("id"),
                    uuid=str(client.get("id")),
                    sub_id=client.get("subId").split("/")[-1] if client.get("subId") else None,
                    username=client.get("email"),
                    status=client.get("enable"),
                    is_online=client.get("is_online"),
                    data_limit=client.get("totalGB"),
                    used_data=client.get("usedData"),
                    expiry_date_unix=client.get("expiryTime")
                )
            )
        
        admin_users = crud.get_user_from_guard_table(db)
        allowed_usernames = {
            user.username for user in admin_users if user.owner == admin_username
        }

        filtered_clients = [c for c in clients if c.username in allowed_usernames]

        return (
            ResponseModel(
                success=True,
                message="Users retrieved successfully", 
                data=filtered_clients,
            ),
            filtered_clients,
        )
        


    if panel.panel_type == "3x-ui":
        admin_task = SanaeiAdminTaskService(admin_username=admin_username, db=db)
        _clients = await admin_task.get_all_users()

        if _clients is None:
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND,
                content={
                    "success": False,
                    "message": "No users found",
                },
            )
        clients = []
        for client in _clients:
            clients.append(
                ClientsOutput(
                    id=client.get("id"),
                    uuid=client.get("uuid"),
                    username=client.get("email"),
                    status=client.get("enable"),
                    is_online=client.get("isOnline"),
                    data_limit=client.get("totalGB"),
                    used_data=(
                        client.get("traffic", {}).get("up", 0)
                        + client.get("traffic", {}).get("down", 0)
                    ),
                    expiry_date=None,
                    expiry_date_unix=client.get("expiryTime"),
                    sub_id=client.get("subId"),
                    flow=client.get("flow"),
                )
            )

        admin_users = crud.get_all_users_from_sanaei_table(db)
        allowed_usernames = {
            user.username for user in admin_users if user.owner == admin_username
        }

        filtered_clients = [c for c in clients if c.username in allowed_usernames]

        return (
            ResponseModel(
                success=True,
                message="Users retrieved successfully",
                data=filtered_clients,
            ),
            filtered_clients,
        )

    elif panel.panel_type == "marzban":
        key = UserListKey(panel.id, panel.url, _admin.id, _admin.username)
        users = list(
            await users_cache.get(
                key,
                functools.partial(
                    _read_marzban_users,
                    panel.url,
                    _admin.username,
                    _admin.marzban_password,
                ),
            )
        )
        return (
            ResponseModel(
                success=True,
                message="Users retrieved successfully",
                data=users,
            ),
            users,
        )

    elif panel.panel_type == "tx-ui":
        admin_task = TxUIAdminTaskService(admin_username=admin_username, db=db)
        _clients = await admin_task.get_all_users()

        if _clients is None:
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND,
                content={
                    "success": False,
                    "message": "No users found",
                },
            )
        clients = []
        for client in _clients:
            up = client.get("up", 0) or 0
            down = client.get("down", 0) or 0

            clients.append(
                ClientsOutput(
                    id=client.get("id"),
                    uuid=client.get("id"),
                    username=client.get("email"),
                    status=client.get("enable", False),
                    is_online=client.get("is_online", False),
                    data_limit=client.get("totalGB", 0),
                    used_data=up + down,
                    expiry_date=None,
                    expiry_date_unix=client.get("expiryTime", 0),
                    sub_id=client.get("subId"),
                    flow=client.get("flow"),
                )
            )
        return (
            ResponseModel(
                success=True,
                message="Users retrieved successfully",
                data=clients,
            ),
            clients,
        )


async def _consumption_change(admin, task, username, operation, request, limit=None):
    admin_id, owner = admin.id, admin.username
    try:
        code, message = await asyncio.to_thread(lambda: asyncio.run(consumption.mutate(
            admin_id, owner, task.api_service_for_main_tasks, username, operation, request, limit,
        )))
    except (BillingDeferred, MarzbanAPIError, RequestException, sqlite3.Error, ValueError):
        logger.warning("Could not verify %s for %s/%s", operation, owner, username, exc_info=True)
        code, message = 503, "Could not confirm the Marzban change. Refresh before retrying."
    if code != 200:
        return JSONResponse(status_code=code, content={"success": False, "message": message})
    customer_stats.record_mutation(owner, operation)
    return ResponseModel(success=True, message=message)


def _owned_by_admin(user: dict, admin_username: str) -> bool:
    """Whether Marzban reports this user as belonging to `admin_username`.

    Compared case-folded: Marzban matches admin names case-insensitively, so a
    reseller stored as "Matinsh" still owns a user whose admin reads "matinsh".
    """
    owner = ((user.get("admin") or {}).get("username")) or ""
    return owner.strip().lower() == (admin_username or "").strip().lower()


async def _confirm_marzban_create(admin_task, admin_username: str, username: str) -> bool:
    """Re-read Marzban to decide whether a create that reported failure actually
    landed.

    `add_user_to_panel` returns False on any error, including a read timeout that
    arrives *after* Marzban has already created the user — the panel this runs
    against is frequently slow, not down, so such a user is readable a few
    seconds later. This retries a handful of times with a short backoff and
    returns True only when the user is present AND owned by this admin. A clean
    "not found" ends it at once; staying unreachable after the retries returns
    False so the caller reports the original failure instead of guessing.
    """
    sudo_api = admin_task.api_service_for_main_tasks
    attempts = 4
    for attempt in range(attempts):
        try:
            user = await sudo_api.get_billing_user(username)
        except Exception as exc:
            logger.warning(
                f"Confirming create of {username} for {admin_username} "
                f"(attempt {attempt + 1}/{attempts}): {exc}"
            )
        else:
            if user is None:
                return False
            return _owned_by_admin(user, admin_username)
        if attempt + 1 < attempts:
            await asyncio.sleep(1.5 * (attempt + 1))
    return False


def _finalize_marzban_create(
    db, admin_check, admin_username: str, user_input, *, on_hold_panel: str | None = None
) -> ResponseModel:
    """Ledger a just-created Marzban user, then charge the reseller for it.

    Ledger first, traffic second — the ordering the usage sync itself uses
    (backend/bot/usage_sync.py). If anything fails between the two, the user is
    at worst recorded-but-not-charged (a one-off under-bill), never
    charged-but-unrecorded, which the twice-daily sync would then bill a second
    time as "created outside the bot". Charges exactly once.
    """
    crud.record_marzban_user(
        db,
        username=user_input.email,
        owner=admin_username,
        data_limit=int(user_input.total or 0),
        source="bot",
    )
    customer_stats.record_mutation(admin_username, "create")
    admin_check.reduce_usage(user_input.total, user_input.total)
    if on_hold_panel:
        _track_on_hold(on_hold_panel, admin_username, user_input.email, user_input.total)
    return ResponseModel(success=True, message="User added successfully")


@consumption.serialize_user_change
@_refreshes_user_list
async def add_new_user(
    admin_username: str, user_input: ClientInput, db: Session
) -> JSONResponse:
    """This function adds a new user to the panel associated with the given admin."""

    _admin = crud.get_admin_by_username(db, admin_username)
    panel = crud.get_panel_by_name(db, _admin.panel)
    
    if not panel:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={
                "success": False,
                "message": "Panel not found",
            },
        )
    
    admin_check = AdminLimiter(admin_username=admin_username, db=db)

    if panel.panel_type == "guard":
        if not admin_check.admin_is_active():
            logger.warning(f"Inactive admin attempted to add user: {admin_username}")
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": "Your admin account is inactive. Contact support.",
                },
            )
        elif not admin_check.check_traffic_limit(user_input.total):
            logger.warning(
                f"Admin {admin_username} exceeded traffic limit when adding user: {user_input.email}"
            )
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": f"Insufficient traffic to add this user, your limit: {round((_admin.traffic) / (1024 ** 3), 1)} GB",
                },
            )

        admin_task = GuardAdminTaskService(admin_username=admin_username, db=db)

        success = await admin_task.add_client_to_panel(user_input)

        if not success:
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={
                    "success": False,
                    "message": f"{success}",
                },
            )
        
        crud.add_user_in_guard_table(db, user_input.email, admin_username)
        admin_check.reduce_usage(user_input.total, user_input.total)
        return ResponseModel(
            success=True,
            message="User added successfully",
        )
        
    if panel.panel_type == "3x-ui":
        if not admin_check.admin_is_active():
            logger.warning(f"Inactive admin attempted to add user: {admin_username}")
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": "Your admin account is inactive. Contact support.",
                },
            )
        elif not admin_check.check_traffic_limit(user_input.total):
            logger.warning(
                f"Admin {admin_username} exceeded traffic limit when adding user: {user_input.email}"
            )
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": f"Insufficient traffic to add this user, your limit: {round((_admin.traffic) / (1024 ** 3), 1)} GB",
                },
            )

        admin_task = SanaeiAdminTaskService(admin_username=admin_username, db=db)
        check_duplicate = await admin_task.get_client_by_email(user_input.email)

        if check_duplicate:
            logger.warning(
                f"Attempt to add user with duplicate email: {user_input.email} by admin: {admin_username}"
            )
            return JSONResponse(
                status_code=status.HTTP_409_CONFLICT,
                content={
                    "success": False,
                    "message": "This email is reserved by another admins",
                },
            )

        success = await admin_task.add_client_to_panel(user_input)

        if not success:
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={
                    "success": False,
                    "message": "Failed to create the user on the panel. Check the username and panel connection.",
                },
            )
        admin_check.reduce_usage(user_input.total, user_input.total)

        crud.add_user_in_sanaei_table(db, user_input.email, admin_username)
        return ResponseModel(
            success=True,
            message="User added successfully",
        )

    if panel.panel_type == "marzban":
        tracked = consumption.enrollment(db, _admin.id)
        if not admin_check.admin_is_active():
            logger.warning(f"Inactive admin attempted to add user: {admin_username}")
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": "Your admin account is inactive. Contact support.",
                },
            )
        elif not tracked and not admin_check.check_traffic_limit(user_input.total):
            logger.warning(
                f"Admin {admin_username} exceeded traffic limit when adding user: {user_input.email}"
            )
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": f"Insufficient traffic to add this user, your limit: {round((_admin.traffic) / (1024 ** 3), 1)} GB",
                },
            )

        admin_task = MarzbanAdminTaskService(admin_username=admin_username, db=db)

        # Admins configured with "all inbounds" always get the live full set from
        # the master panel at creation time (complementing the per-login refresh),
        # so inbounds added/removed upstream are reflected immediately.
        if _admin.marzban_all_inbounds:
            try:
                live = await admin_task.api_service_for_main_tasks.get_inbounds()
                admin_task.api_service.inbounds = live
                _admin.marzban_inbounds = json.dumps(live)
                db.commit()
            except Exception as e:
                logger.error(
                    f"Failed to resolve all-inbounds for admin {admin_username}: {e}"
                )

        # «Validity from first connection»: only worth tracking when the create
        # really went out as on hold (days > 0), see ClientInput.on_hold_seconds.
        held_panel = panel.name if user_input.on_hold_seconds() else None

        if tracked:
            created = await _consumption_change(
                _admin, admin_task, user_input.email, "create",
                lambda _: admin_task.api_service.create_user(user_input), int(user_input.total),
            )
            if held_panel and getattr(created, "success", False):
                _track_on_hold(held_panel, admin_username, user_input.email, user_input.total)
            return created
        existing_user = await admin_task.get_user_by_username(user_input.email)
        if isinstance(existing_user, dict) and existing_user.get("username"):
            # The username is already on Marzban. If it belongs to this admin and
            # the ledger never recorded it, an earlier create landed on the panel
            # but its HTTP response was lost (the panel is often slow), and this
            # request is the reseller's retry hitting that orphan. Adopt and
            # charge it once here, instead of refusing and leaving the twice-daily
            # usage sync to bill it as "created outside the bot". A user owned by
            # anyone else is a genuine conflict and still refused.
            if _owned_by_admin(existing_user, admin_username) and (
                crud.get_marzban_user(db, admin_username, user_input.email) is None
            ):
                logger.warning(
                    f"Adopting orphaned Marzban user {user_input.email} for admin "
                    f"{admin_username}: already on the panel but never ledgered"
                )
                return _finalize_marzban_create(
                    db, admin_check, admin_username, user_input,
                    on_hold_panel=panel.name if existing_user.get("status") == "on_hold" else None,
                )
            logger.warning(
                f"Attempt to add duplicate user: {user_input.email} by admin: {admin_username}"
            )
            return JSONResponse(
                status_code=status.HTTP_409_CONFLICT,
                content={
                    "success": False,
                    "message": "This username already exists on the panel",
                },
            )

        success = await admin_task.add_user_to_panel(user_input)

        if not success:
            # add_user_to_panel returns False on any error, including a read
            # timeout that arrives after Marzban has already created the user.
            # Confirm against the panel before giving up: a user that really
            # exists and belongs to this admin was created and must be ledgered,
            # or the usage sync will later charge the reseller for their own sale.
            if await _confirm_marzban_create(admin_task, admin_username, user_input.email):
                logger.warning(
                    f"Create of {user_input.email} for {admin_username} reported failure "
                    f"but the user exists on the panel; recording it"
                )
                return _finalize_marzban_create(
                    db, admin_check, admin_username, user_input, on_hold_panel=held_panel
                )
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={
                    "success": False,
                    "message": "Failed to create the user on the panel. Check the username and panel connection.",
                },
            )
        # Ledger row for the usage sync: this user was paid for here, so it must
        # not be reported as debt later.
        return _finalize_marzban_create(
            db, admin_check, admin_username, user_input, on_hold_panel=held_panel
        )

    if panel.panel_type == "tx-ui":
        if not admin_check.admin_is_active():
            logger.warning(f"Inactive admin attempted to add user: {admin_username}")
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": "Your admin account is inactive. Contact support.",
                },
            )
        elif not admin_check.check_traffic_limit(user_input.total):
            logger.warning(
                f"Admin {admin_username} exceeded traffic limit when adding user: {user_input.email}"
            )
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": f"Insufficient traffic to add this user, your limit: {round((_admin.traffic) / (1024 ** 3), 1)} GB",
                },
            )

        admin_task = TxUIAdminTaskService(admin_username=admin_username, db=db)
        check_duplicate = await admin_task.get_client_by_email(user_input.email)

        if check_duplicate:
            logger.warning(
                f"Attempt to add user with duplicate email: {user_input.email} by admin: {admin_username}"
            )
            return JSONResponse(
                status_code=status.HTTP_409_CONFLICT,
                content={
                    "success": False,
                    "message": "This email is reserved by another admins",
                },
            )

        success = await admin_task.add_client_to_panel(user_input)

        if not success:
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={
                    "success": False,
                    "message": "Failed to create the user on the panel. Check the username and panel connection.",
                },
            )
        admin_check.reduce_usage(user_input.total, user_input.total)
        return ResponseModel(
            success=True,
            message="User added successfully",
        )


@consumption.serialize_user_change
@_refreshes_user_list
async def update_a_user(
    admin_username: str, uuid: str, user_input: ClientUpdateInput, db: Session
) -> JSONResponse:
    """This function updates an existing user in the panel associated with the given admin."""

    _admin = crud.get_admin_by_username(db, admin_username)
    panel = crud.get_panel_by_name(db, _admin.panel)
    
    if not panel:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={
                "success": False,
                "message": "Panel not found",
            },
        )
    
    admin_check = AdminLimiter(admin_username=admin_username, db=db)

    if panel.panel_type == "guard":
        if not admin_check.admin_is_active():
            logger.warning(f"Inactive admin attempted to update user: {admin_username}")
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": "Your admin account is inactive. Contact support.",
                },
            )
        elif not admin_check.check_traffic_limit(user_input.total):
            logger.warning(
                f"Admin {admin_username} exceeded traffic limit when updating user: {user_input.email}"
            )
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": f"Insufficient traffic to update this user, your limit: {round((_admin.traffic) / (1024 ** 3), 1)} GB",
                },
            )

        admin_task = GuardAdminTaskService(admin_username=admin_username, db=db)
        clients = await admin_task.get_all_users()
        user_info = next((client for client in clients if client.get("id") == int(uuid)), None)

        if not user_info:
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND,
                content={
                    "success": False,
                    "message": "User not found",
                },
            )

        extra_traffic = (
            user_input.total - user_info.get("totalGB", 0)
            if user_input.total > user_info.get("totalGB", 0)
            else 0
        )

        update_user = await admin_task.update_client_in_panel(user_info.get("username"), user_input)

        if not update_user:
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={
                    "success": False,
                    "message": "Failed to update user",
                },
            )

        admin_check.reduce_usage(user_input.total, extra_traffic)
        increase_traffic = user_info.get("totalGB", 0) - user_input.total 
        admin_check.increase_usage(increase_traffic if increase_traffic > 0 else 0)
        
        return ResponseModel(
            success=True,
            message="User updated successfully",
        )

    if panel.panel_type == "3x-ui":
        if not admin_check.admin_is_active():
            logger.warning(f"Inactive admin attempted to update user: {admin_username}")
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": "Your admin account is inactive. Contact support.",
                },
            )
        elif not admin_check.check_traffic_limit(user_input.total):
            logger.warning(
                f"Admin {admin_username} exceeded traffic limit when updating user: {uuid}"
            )
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": f"Insufficient traffic to update this user, your limit: {round((_admin.traffic) / (1024 ** 3), 1)} GB",
                },
            )

        admin_task = SanaeiAdminTaskService(admin_username=admin_username, db=db)
        all_users = await admin_task.get_all_users()
        user_info = next((user for user in all_users if user.get("email") == user_input.email), None)

        if not user_info:
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND,
                content={
                    "success": False,
                    "message": "User not found",
                },
            )

        

        update_user = await admin_task.update_client_in_panel(uuid, user_input)

        if not update_user:
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={
                    "success": False,
                    "message": "Failed to update user",
                },
            )

        extra_traffic = (
            user_input.total - user_info.get("totalGB", 0)
            if user_input.total > user_info.get("totalGB", 0)
            else 0
        )
        admin_check.reduce_usage(user_input.total, extra_traffic)
        increase_traffic = user_info.get("totalGB", 0) - user_input.total 
        admin_check.increase_usage(increase_traffic if increase_traffic > 0 else 0)
        

        return ResponseModel(
            success=True,
            message="User updated successfully",
        )

    if panel.panel_type == "marzban":
        if not admin_check.admin_is_active():
            logger.warning(f"Inactive admin attempted to update user: {admin_username}")
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": "Your admin account is inactive. Contact support.",
                },
            )

        admin_task = MarzbanAdminTaskService(admin_username=admin_username, db=db)
        if consumption.enrollment(db, _admin.id):
            def update_tracked(raw):
                payload = user_input
                if not payload.enable and str(raw.get("status") or "").lower() in ("limited", "expired"):
                    payload = payload.model_copy(update={"enable": True})
                hold = _on_hold_seconds_for_update(raw, payload)
                if hold:
                    return admin_task.api_service.update_user(
                        payload.email, payload, on_hold_seconds=hold
                    )
                return admin_task.api_service.update_user(payload.email, payload)

            return await _consumption_change(
                _admin, admin_task, user_input.email, "update", update_tracked, int(user_input.total),
            )
        user_info = await admin_task.get_user_by_username(user_input.email)

        if not isinstance(user_info, dict) or not user_info.get("username"):
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND,
                content={
                    "success": False,
                    "message": "User not found",
                },
            )

        # Marzban derives "limited" and "expired" itself; "disabled" is the only
        # state an admin sets deliberately. The edit form sends back whatever
        # status it was showing, so topping up a user who had run out of data or
        # time would write that derived state back as a real disable. Revive
        # those instead, and leave a deliberate disable alone.
        previous_status = str(user_info.get("status") or "").lower()
        if not user_input.enable and previous_status in ("limited", "expired"):
            user_input = user_input.model_copy(update={"enable": True})
            logger.info(
                f"Reactivating {user_input.email} on update: was {previous_status}"
            )

        old_total = int(user_info.get("data_limit") or 0)
        new_total = int(user_input.total or 0)
        used = int(user_info.get("used_traffic") or 0)
        # Charge only the increase in committed traffic (committed = max(limit, used)).
        # Already-consumed traffic is never refunded when lowering the limit.
        charge = max(new_total, used) - max(old_total, used)

        if charge > 0 and not admin_check.check_traffic_limit(charge):
            logger.warning(
                f"Admin {admin_username} exceeded traffic limit when updating user: {user_input.email}"
            )
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": f"Insufficient traffic to update this user, your limit: {round((_admin.traffic) / (1024 ** 3), 1)} GB",
                },
            )

        update_user = await admin_task.update_user_in_panel(
            user_input.email,
            user_input,
            on_hold_seconds=_on_hold_seconds_for_update(user_info, user_input),
        )

        if not update_user:
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={
                    "success": False,
                    "message": "Failed to update user",
                },
            )

        admin_check.apply_update(old_total, new_total, used)
        # Keep the ledger's stored limit in step: a raised limit is extra
        # quota the sync charges for, so it must see the new figure.
        crud.record_marzban_user(
            db,
            username=user_input.email,
            owner=admin_username,
            data_limit=new_total,
            source="bot",
        )
        return ResponseModel(
            success=True,
            message="User updated successfully",
        )

    elif panel.panel_type == "tx-ui":
        if not admin_check.admin_is_active():
            logger.warning(f"Inactive admin attempted to update user: {admin_username}")
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": "Your admin account is inactive. Contact support.",
                },
            )
        elif not admin_check.check_traffic_limit(user_input.total):
            logger.warning(
                f"Admin {admin_username} exceeded traffic limit when updating user: {user_input.email}"
            )
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": f"Insufficient traffic to update this user, your limit: {round((_admin.traffic) / (1024 ** 3), 1)} GB",
                },
            )
        admin_task = TxUIAdminTaskService(admin_username=admin_username, db=db)
        users = await admin_task.get_all_users()
        for user in users:
            if user.get("id") == uuid:
                user_info = user
                break

        extra_traffic = (
            user_input.total - user_info.get("totalGB", 0)
            if user_input.total > user_info.get("totalGB", 0)
            else 0
        )

        update_user = await admin_task.update_client_in_panel(uuid, user_input)

        if not update_user:
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={
                    "success": False,
                    "message": "Failed to update user",
                },
            )

        admin_check.reduce_usage(user_input.total, extra_traffic)
        return ResponseModel(
            success=True,
            message="User updated successfully",
        )


@consumption.serialize_user_change
@_refreshes_user_list
async def reset_a_user_usage(
    admin_username: str, email: str, db: Session
) -> JSONResponse:
    """This function resets a user's usage statistics in the panel associated with the given admin."""

    _admin = crud.get_admin_by_username(db, admin_username)
    panel = crud.get_panel_by_name(db, _admin.panel)    
    if not panel:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={
                "success": False,
                "message": "Panel not found",
            },
        )
    admin_check = AdminLimiter(admin_username=admin_username, db=db)

    if panel.panel_type == "guard":
        if not admin_check.admin_is_active():
            logger.warning(
                f"Inactive admin attempted to reset user usage: {admin_username}"
            )
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": "Your admin account is inactive. Contact support.",
                },
            )

        admin_task = GuardAdminTaskService(admin_username=admin_username, db=db)
        clients = await admin_task.get_all_users()
        user_info = next(
            (
                client for client in clients
                if client.get("username") == email
            ),
            None
        )

        if not user_info:
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND,
                content={
                    "success": False,
                    "message": "User not found",
                },
            )

        if not admin_check.check_traffic_limit(user_info.get("totalGB", 0)):
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": f"Insufficient traffic to reset usage for this user, your limit: {round((_admin.traffic) / (1024 ** 3), 1)} GB",
                },
            )
        usage_user_traffic = user_info.get("usedData", 0)
        reset_usage = await admin_task.reset_client_usage(email)

        if not reset_usage:
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={
                    "success": False,
                    "message": "Failed to reset user usage",
                },
            )
        admin_check.reduce_usage(user_info.get("totalGB", 0), usage_user_traffic)
        return ResponseModel(
            success=True,
            message="User usage reset successfully",
        )
    if panel.panel_type == "3x-ui":
        if not admin_check.admin_is_active():
            logger.warning(
                f"Inactive admin attempted to reset user usage: {admin_username}"
            )
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": "Your admin account is inactive. Contact support.",
                },
            )

        admin_task = SanaeiAdminTaskService(admin_username=admin_username, db=db)
        all_users = await admin_task.get_all_users()
        user_info = next(
            (
                user for user in all_users
                if user.get("email") == email
            ),
            None
        )

        if not admin_check.check_traffic_limit(user_info["totalGB"]):
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": f"Insufficient traffic to reset usage for this user, your limit: {round((_admin.traffic) / (1024 ** 3), 1)} GB",
                },
            )
        traffic = user_info.get("traffic", {})

        usage_user_traffic = (
            traffic.get("up", 0) +
            traffic.get("down", 0)
        )

        total_gb = user_info.get("totalGB", 0)

        reset_usage = await admin_task.reset_client_usage(email)

        if usage_user_traffic > total_gb:
            usage_traffic = total_gb
        else:
            usage_traffic = usage_user_traffic

        if not reset_usage:
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={
                    "success": False,
                    "message": "Failed to reset user usage",
                },
            )
        admin_check.reduce_usage(user_info["totalGB"], usage_traffic)
        return ResponseModel(
            success=True,
            message="User usage reset successfully",
        )

    if panel.panel_type == "marzban":
        if not admin_check.admin_is_active():
            logger.warning(
                f"Inactive admin attempted to reset user usage: {admin_username}"
            )
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": "Your admin account is inactive. Contact support.",
                },
            )

        admin_task = MarzbanAdminTaskService(admin_username=admin_username, db=db)
        if consumption.enrollment(db, _admin.id):
            return await _consumption_change(
                _admin, admin_task, email, "reset", lambda _: admin_task.api_service.reset_user_traffic(email),
            )
        user_info = await admin_task.get_user_by_username(email)
        if not user_info:
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND,
                content={
                    "success": False,
                    "message": "User not found",
                },
            )
        freed = min(
            int(user_info.get("used_traffic") or 0),
            int(user_info.get("data_limit") or 0),
        )
        if freed > 0 and not admin_check.check_traffic_limit(freed):
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": f"Insufficient traffic to reset usage for this user, your limit: {round((_admin.traffic) / (1024 ** 3), 1)} GB",
                },
            )
        reset_usage = await admin_task.reset_user_usage_in_panel(email)

        if not reset_usage:
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={
                    "success": False,
                    "message": "Failed to reset user usage",
                },
            )
        admin_check.charge(freed)
        return ResponseModel(
            success=True,
            message="User usage reset successfully",
        )

    elif panel.panel_type == "tx-ui":
        if not admin_check.admin_is_active():
            logger.warning(
                f"Inactive admin attempted to reset user usage: {admin_username}"
            )
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": "Your admin account is inactive. Contact support.",
                },
            )

        admin_task = TxUIAdminTaskService(admin_username=admin_username, db=db)
        user_info = await admin_task.get_client_by_email(email)
        if not user_info:
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND,
                content={
                    "success": False,
                    "message": "User not found",
                },
            )
        if not admin_check.check_traffic_limit(user_info.get("total", 0)):
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": f"Insufficient traffic to reset usage for this user, your limit: {round((_admin.traffic) / (1024 ** 3), 1)} GB",
                },
            )
        usage_user_traffic = user_info.get("up", 0) + user_info.get("down", 0)
        reset_usage = await admin_task.reset_client_usage(email)

        if usage_user_traffic > user_info.get("total", 0):
            usage_traffic = user_info.get("total", 0)
        else:
            usage_traffic = usage_user_traffic

        if not reset_usage:
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={
                    "success": False,
                    "message": "Failed to reset user usage",
                },
            )
        admin_check.reduce_usage(user_info.get("total", 0), usage_traffic)
        return ResponseModel(
            success=True,
            message="User usage reset successfully",
        )


@consumption.serialize_user_change
@_refreshes_user_list
async def delete_a_user(
    admin_username: str, uuid: str, db: Session, refund_unused: bool = False
) -> bool:
    """This function deletes a user from the panel associated with the given admin.

    `refund_unused` is for deletions the panel decides on itself (the on-hold
    cleanup): the unused volume then goes back to the reseller even when their
    account does not return traffic on delete, since they did not choose it.
    """

    _admin = crud.get_admin_by_username(db, admin_username)
    panel = crud.get_panel_by_name(db, _admin.panel)
    
    if not panel:
        return False
    
    admin_check = AdminLimiter(admin_username=admin_username, db=db)

    if panel.panel_type == "guard":
        if not admin_check.admin_is_active():
            logger.warning(f"Inactive admin attempted to delete user: {admin_username}")
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": "Your admin account is inactive. Contact support.",
                },
            )

        admin_task = GuardAdminTaskService(admin_username=admin_username, db=db)
        users = await admin_task.get_all_users()

        user_info = None
        for user in users:
            if user.get("id") == int(uuid):
                user_info = user
                break

        if not user_info:
            logger.warning(
                f"User with uuid {uuid} not found for deletion by admin {admin_username}"
            )
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND,
                content={
                    "success": False,
                    "message": "User not found",
                },
            )

        total = user_info.get("totalGB", 0)
        used = user_info.get("usedData", 0)
        traffic = total - used
        if traffic < 0:
            traffic = 0

        delete_user = await admin_task.delete_client_from_panel(user_info.get("username"))

        if not delete_user:
            logger.error(f"Failed to delete user {uuid} by admin {admin_username}")
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={
                    "success": False,
                    "message": "Failed to delete user",
                },
            )

        crud.remove_user_from_guard_table(db, user_info["username"])

        admin_check.increase_usage(traffic)
        logger.info(
            f"User {user_info['email']} deleted by admin {admin_username}, traffic returned: {round(traffic / (1024 ** 3), 2)} GB"
        )

        crud.remove_user_from_sanaei_table(db, user_info["email"])
        return ResponseModel(
            success=True,
            message="User deleted successfully",
        )      


    if panel.panel_type == "3x-ui":
        if not admin_check.admin_is_active():
            logger.warning(f"Inactive admin attempted to delete user: {admin_username}")
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": "Your admin account is inactive. Contact support.",
                },
            )

        admin_task = SanaeiAdminTaskService(admin_username=admin_username, db=db)
        users = await admin_task.get_all_users()

        # Find user
        user_info = None
        for user in users:
            if user.get("uuid") == uuid:
                user_info = user
                break

        if not user_info:
            logger.warning(
                f"User with uuid {uuid} not found for deletion by admin {admin_username}"
            )
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND,
                content={
                    "success": False,
                    "message": "User not found",
                },
            )

        total = user_info.get("totalGB", user_info.get("total", 0)) or 0
        _traffic_dict = user_info.get("traffic", {}) or {}
        used = (_traffic_dict.get("up", 0) or 0) + (_traffic_dict.get("down", 0) or 0)
        traffic = max(total - used, 0)

        delete_user = await admin_task.delete_client_from_panel(uuid)

        if not delete_user:
            logger.error(f"Failed to delete user {uuid} by admin {admin_username}")
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={
                    "success": False,
                    "message": "Failed to delete user",
                },
            )

        admin_check.increase_usage(traffic)
        logger.info(
            f"User {user_info['email']} deleted by admin {admin_username}, traffic returned: {round(traffic / (1024 ** 3), 2)} GB"
        )

        crud.remove_user_from_sanaei_table(db, user_info["email"])
        return ResponseModel(
            success=True,
            message="User deleted successfully",
        )

    if panel.panel_type == "marzban":
        username = uuid  # Marzban uses username as identifier
        if not admin_check.admin_is_active():
            logger.warning(f"Inactive admin attempted to delete user: {admin_username}")
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": "Your admin account is inactive. Contact support.",
                },
            )

        admin_task = MarzbanAdminTaskService(admin_username=admin_username, db=db)
        if consumption.enrollment(db, _admin.id):
            # The consumption ledger decides what comes back here.
            deleted = await _consumption_change(
                _admin, admin_task, username, "delete", lambda _: admin_task.api_service.delete_user(username),
            )
            if getattr(deleted, "success", False):
                _forget_pin(admin_username, username)
            return deleted
        user_info = await admin_task.get_user_by_username(username)

        if not user_info:
            logger.warning(
                f"User with username {username} not found for deletion by admin {admin_username}"
            )
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND,
                content={
                    "success": False,
                    "message": "User not found",
                },
            )

        traffic = max(user_info.get("data_limit", 0) - user_info.get("used_traffic", 0), 0)

        delete_user = await admin_task.delete_user_from_panel(username)

        if not delete_user:
            logger.error(f"Failed to delete user {username} by admin {admin_username}")
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={
                    "success": False,
                    "message": "Failed to delete user",
                },
            )

        admin_check.increase_usage(traffic)
        if refund_unused and not _admin.delete_return_traffic:
            admin_check.refund(traffic)
        logger.info(
            f"User {user_info['username']} deleted by admin {admin_username}, traffic returned: {round(traffic / (1024 ** 3), 2)} GB"
        )
        crud.delete_marzban_user(db, owner=admin_username, username=username)
        _forget_pin(admin_username, username)

        return ResponseModel(
            success=True,
            message="User deleted successfully",
        )

    elif panel.panel_type == "tx-ui":
        if not admin_check.admin_is_active():
            logger.warning(f"Inactive admin attempted to delete user: {admin_username}")
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": "Your admin account is inactive. Contact support.",
                },
            )

        admin_task = TxUIAdminTaskService(admin_username=admin_username, db=db)
        users = await admin_task.get_all_users()

        # Find user
        user_info = None
        for user in users:
            if user.get("id") == uuid:
                user_info = user
                break

        _traffic_dict = user_info.get("traffic", {}) or {}
        traffic = max(
            user_info.get("totalGB", 0) - (
                (_traffic_dict.get("up", 0) or 0) + (_traffic_dict.get("down", 0) or 0)
            ), 0
        )

        delete_user = await admin_task.delete_client_from_panel(uuid)

        if not delete_user:
            logger.error(f"Failed to delete user {uuid} by admin {admin_username}")
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={
                    "success": False,
                    "message": "Failed to delete user",
                },
            )

        admin_check.increase_usage(traffic)
        logger.info(
            f"User {user_info['email']} deleted by admin {admin_username}, traffic returned: {round(traffic / (1024 ** 3), 2)} GB"
        )

        return ResponseModel(
            success=True,
            message="User deleted successfully",
        )
