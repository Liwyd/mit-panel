import asyncio
import json
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from sqlalchemy.orm import Session
from jose import jwt, JWTError

from backend.auth.hash import verify_password
from backend.db.engin import get_db
from backend.db import crud
from backend.bot import db as bot_db
from backend.config import config
from backend.utils.logger import logger

router = APIRouter(tags=["Login"])
oauth2_scheme = OAuth2PasswordBearer(tokenUrl=f"/api/login")

# References to in-flight background maintenance tasks; without them asyncio
# may garbage-collect a fire-and-forget task before it finishes.
_bg_tasks: set[asyncio.Task] = set()


async def _refresh_all_inbounds(admin_username: str) -> None:
    """Re-sync an admin's stored inbound list from its Marzban panel.

    Side maintenance, deliberately outside the login response: the Marzban
    read retries three times at its full request timeout, and while it was
    awaited inside the login every all-inbounds admin could sit ~30s whenever
    the upstream panel was slow — past the seller bots' 8s deadline, which
    turned Marzban slowness into failed deliveries for paying customers
    (production, 2026-11-16). The login answers with the token immediately;
    this runs afterwards on its own session and never raises — the usage-sync
    scheduler refreshes these lists periodically anyway.
    """
    try:
        from backend.db import engin

        db = engin.sessionLocal()
        try:
            admin = crud.get_admin_by_username(db, admin_username)
            if not admin or not admin.marzban_all_inbounds:
                return
            panel = crud.get_panel_by_name(db, name=admin.panel)
            if not panel or panel.panel_type != "marzban":
                return
            from backend.services.marzban import APIService

            svc = APIService(
                url=panel.url,
                username=panel.username,
                password=panel.password,
            )
            live_inbounds = await svc.get_inbounds()
            admin.marzban_inbounds = json.dumps(live_inbounds)
            db.commit()
        finally:
            db.close()
    except Exception as e:
        logger.error(f"Failed to refresh all-inbounds for admin {admin_username}: {e}")


def create_access_token(data: dict):
    to_encode = data.copy()
    to_encode.update(
        {"exp": datetime.now() + timedelta(seconds=config.JWT_ACCESS_TOKEN_EXPIRES)}
    )
    encoded_jwt = jwt.encode(to_encode, config.JWT_SECRET_KEY, algorithm="HS256")
    return encoded_jwt


# Why a locked admin can't get in, keyed by the reason the lock recorded.
# English like every other API message; the frontend translates them.
SUSPENDED_MESSAGES = {
    "unpaid_invoice": "Your panel is suspended because an invoice is overdue. Pay it in the bot to restore access.",
    "unpaid_debt": "Your panel is suspended because your weekly balance is unpaid. Top up in the bot to restore access.",
    "reseller": "Your panel has been locked by your reseller. Contact them to restore access.",
}
SUSPENDED_DEFAULT_MESSAGE = "Your panel has been suspended. Contact support."


def suspended_message(reason: str) -> str:
    return SUSPENDED_MESSAGES.get(reason, SUSPENDED_DEFAULT_MESSAGE)


# A reseller's own address is /r/<slug>/. The middleware in backend/app.py
# rewrites such a request onto the ordinary routes and leaves the slug on
# `request.state`; everything below is how auth tells the two apart.
RESELLER_LINK_MESSAGE = "لطفاً از لینک پنل نماینده‌ی خود وارد شوید"


def reseller_slug_of(request: Request) -> str | None:
    """The `/r/<slug>/` this request came in under, or None on the main path."""
    return getattr(request.state, "reseller_slug", None)


def reseller_link_required() -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="reseller_link")


def _requires_reseller_brand_safely(username: str) -> bool:
    """Whether this account must use its reseller's address. Fails open on a
    reseller-table hiccup so ordinary admins are not locked out of MIT."""
    try:
        from backend.bot import reseller

        return reseller.requires_branded_login(username)
    except Exception:
        logger.exception("reseller membership lookup failed; allowing main-path access")
        return False


def get_current_admin(
    request: Request,
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, config.JWT_SECRET_KEY, algorithms=["HS256"])
        username: str = payload.get("sub")
        if username is None:
            raise credentials_exception

        # Which address the token is used on. On the main path a reseller's
        # member is sent to their reseller's link; on /r/<slug>/ only that
        # reseller and their members are let in (a superadmin token is not, and
        # gets the same 401 as any other stranger, so the path reveals nothing).
        slug = reseller_slug_of(request)
        if slug is None:
            if payload.get("role") == "admin" and _requires_reseller_brand_safely(username):
                raise reseller_link_required()
        else:
            from backend.bot import reseller

            if payload.get("role") != "admin" or not reseller.may_use_slug(username, slug):
                raise credentials_exception

        # A JWT stays valid for days; an admin locked out since it was issued
        # must not keep using it. 401 (not 403) so the frontend treats it like
        # any expired session and lands on the login screen, where the lock
        # itself is explained.
        if payload.get("role") == "admin" and bot_db.is_locked_admin(username):
            # The lock is the enforcement; the reason is what the login page
            # shows instead of a bare refusal. Only looked up on this branch,
            # so an unlocked admin's request still costs no extra query.
            detail = "Could not validate credentials"
            try:
                locked_admin = crud.get_admin_by_username(db, username)
                if locked_admin and locked_admin.suspended_reason:
                    detail = suspended_message(locked_admin.suspended_reason)
            except Exception:
                pass  # reason is a nicety; the 401 below is what matters
            logger.info(f"Rejected request from locked admin: {username}")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=detail,
            )

        return {
            "username": username,
            "role": payload.get("role"),
            "panel": payload.get("panel"),
        }

    except JWTError:
        raise credentials_exception


def get_current_superadmin(admin: dict = Depends(get_current_admin)):
    """Verify that the current user is a superadmin"""
    if admin.get("role") != "superadmin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. Only superadmin can access this endpoint",
        )
    return admin


def verify_bot_api_key(request: Request, x_bot_api_key: str = Header(..., alias="X-Bot-Api-Key")):
    """Shared-secret auth for the top-up bot's service-to-service calls.

    If BOT_API_KEY isn't configured yet, the bot endpoints stay locked (403)
    rather than ever matching on an empty/unset value. Services never call
    through a reseller's /r/<slug>/ address, so it is refused there too.
    """
    if (
        not config.BOT_API_KEY
        or x_bot_api_key != config.BOT_API_KEY
        or reseller_slug_of(request) is not None
    ):
        raise HTTPException(status_code=403, detail="Invalid bot API key")


@router.post("/login", description="Admin login")
async def login_for_access_token(
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
):
    slug = reseller_slug_of(request)
    if slug is not None:
        # Under /r/<slug>/ only that reseller and their members may sign in.
        # Everyone else (the superadmin included) is told exactly what a wrong
        # password is told, before any password is looked at.
        from backend.bot import reseller

        if form_data.username == config.ADMIN_USERNAME or not reseller.may_use_slug(
            form_data.username, slug
        ):
            logger.warning(f"Refused login on a reseller address for: {form_data.username}")
            return JSONResponse(
                status_code=status.HTTP_401_UNAUTHORIZED,
                content={"success": False, "message": "Incorrect username or password"},
            )

    # Check for superadmin credentials
    if (
        slug is None
        and form_data.username == config.ADMIN_USERNAME
        and form_data.password == config.ADMIN_PASSWORD
    ):
        logger.info(f"SuperAdmin login successful: {form_data.username}")
        access_token = create_access_token(
            data={
                "sub": form_data.username,
                "role": "superadmin",
                "panel": "main",
            }
        )
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={
                "success": True,
                "message": "Login successful",
                "data": {"access_token": access_token, "token_type": "bearer"},
            },
        )

    # Check for regular admin credentials
    admin = crud.get_admin_by_username(db, form_data.username)
    # Shown before the password check: the lock swapped the hash, so a locked
    # admin is typing the old one and "incorrect password" would leave them
    # guessing. Guarded by the lock itself — a reason whose lock was already
    # released can never keep anyone out.
    if (
        admin
        and admin.suspended_reason
        and bot_db.is_locked_admin(admin.username)
    ):
        logger.info(f"Suspended admin login attempt: {admin.username}")
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={
                "success": False,
                "message": suspended_message(admin.suspended_reason),
            },
        )
    if not admin or not verify_password(form_data.password, admin.hashed_password):
        logger.warning(f"Failed login attempt for username: {form_data.username}")
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"success": False, "message": "Incorrect username or password"},
        )

    # The password is right, so it is safe to say where this login belongs: a
    # reseller's member signs in on their reseller's own address, never here.
    if slug is None:
        if _requires_reseller_brand_safely(admin.username):
            logger.info(f"Member login on the main address refused: {admin.username}")
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "message": RESELLER_LINK_MESSAGE,
                    "detail": "reseller_link",
                },
            )

    # Password verification already passed against whatever hash is stored —
    # for a locked admin that is the known lock password, which must still
    # not open the dashboard.
    if bot_db.is_locked_admin(admin.username):
        logger.info(f"Locked admin login attempt: {admin.username}")
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={
                "success": False,
                "message": "Your account is temporarily locked. Settle your outstanding invoices to regain access.",
            },
        )

    # If this admin is set to use ALL inbounds of its Marzban panel, re-sync the
    # stored inbound list from the master panel — but never inline. The Marzban
    # read retries 3x at its full timeout, and while it was awaited inside this
    # response a slow upstream panel delayed every all-inbounds login by ~30s,
    # past the seller bots' 8s deadline: paid customers got "context deadline
    # exceeded" instead of their panel. Schedule it and answer now.
    if admin.marzban_all_inbounds:
        task = asyncio.create_task(_refresh_all_inbounds(admin.username))
        _bg_tasks.add(task)
        task.add_done_callback(_bg_tasks.discard)

    logger.info(f"Admin login successful: {admin.username}")
    access_token = create_access_token(
        data={"sub": admin.username, "role": "admin", "panel": admin.panel}
    )
    data = {"access_token": access_token, "token_type": "bearer"}
    # A reseller's own login also carries their look, so the panel opens in it
    # instead of flashing MIT's until the first dashboard answer. Nobody else's
    # response changes; a failure here only costs that nicety.
    try:
        from backend.bot import reseller

        own = reseller.active_by_username(admin.username)
        if own is not None:
            branding = reseller.branding_for_admin(admin.id)
            if branding is not None:
                data["branding"] = branding
    except Exception:
        logger.exception("could not attach the reseller's branding to the login")
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={
            "success": True,
            "message": "Login successful",
            "data": data,
        },
    )
