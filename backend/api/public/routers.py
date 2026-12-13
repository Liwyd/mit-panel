from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from backend.db import crud
from backend.db.engin import get_db
from backend.auth import get_current_admin
from backend.schema.output import AdminOutput, ResponseModel, PanelOutput
from backend.services import get_all_users_from_panel
from backend.utils.settings_store import (
    get_public_branding,
    get_logo_path,
    logo_media_type,
)
from backend.utils.banners import get_banner_path, banner_media_type
from backend.config import __version__

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


def _metered_usage(admin_id: int) -> dict | None:
    from backend.bot import metering

    try:
        return metering.usage(admin_id)
    except Exception as exc:
        # The dashboard must never break over the usage tile.
        from backend.utils.logger import logger

        logger.warning(f"metered usage unavailable for admin {admin_id}: {exc}")
        return None


def _pinned_users(username: str) -> list[dict]:
    from backend.bot import db as bot_db

    try:
        return bot_db.list_pins(username)
    except Exception as exc:
        # The dashboard must never break over pins.
        from backend.utils.logger import logger

        logger.warning(f"pinned users unavailable for {username}: {exc}")
        return []


def _superadmin_overview(db: Session) -> dict:
    return {
        "admins": [AdminOutput.from_orm(admin) for admin in crud.get_all_admins(db)],
        "panels": [PanelOutput.from_orm(panel) for panel in crud.get_all_panels(db)],
    }


def _admin_context(db: Session, username: str) -> dict:
    """Everything the sub-admin dashboard needs from SQLite, in one go.

    Runs on a worker thread: these are blocking SQLite reads, and done on the
    event loop they delayed every other request. `admin` and `panel` are the
    loaded rows, handed on so the user list does not look them up again; their
    columns are already loaded, so reading them back on the loop issues no
    query.
    """
    admin_data = crud.get_admin_by_username(db, username)
    panel_data = crud.get_panel_by_name(db, admin_data.panel)
    news_data = crud.get_news(db)
    return {
        "admin": admin_data,
        "panel": panel_data,
        "news": [
            {
                "id": news.id,
                "message": news.message,
                "has_banner": get_banner_path(news.id) is not None,
            }
            for news in news_data
        ],
        # «ادمین ویژه»: billed for real usage. Only GB, never prices;
        # absent for everyone else, so their dashboard is unchanged.
        "metered": _metered_usage(admin_data.id),
        "pinned": _pinned_users(username),
    }


@router.get("/", description="Get dashboard data")
async def read_dashboard_data(
    db: Session = Depends(get_db), current_admin: dict = Depends(get_current_admin)
):
    # The session is handed to a worker thread and used there one call at a
    # time while this coroutine waits; it is never used from two threads at
    # once, which is all SQLAlchemy asks (and the engine allows cross-thread
    # connections, see check_same_thread in backend/db/engin.py).
    if current_admin["role"] == "superadmin":
        return ResponseModel(
            success=True,
            message="Data retrieved successfully",
            data=await run_in_threadpool(_superadmin_overview, db),
        )

    if current_admin["role"] == "admin":
        context = await run_in_threadpool(_admin_context, db, current_admin["username"])
        admin_data, panel_data = context["admin"], context["panel"]
        _, users = await get_all_users_from_panel(
            admin_username=current_admin["username"],
            db=db,
            admin=admin_data,
            panel=panel_data,
        )

        return ResponseModel(
            success=True,
            message="Data retrieved successfully",
            data={
                "remaining_traffic": admin_data.traffic,
                "initial_traffic": admin_data.initial_traffic,
                "expiry_time": admin_data.expiry_date,
                "news": context["news"],
                "sub_url": panel_data.sub_url,
                "can_revoke_subscription": panel_data.panel_type == "marzban",
                # Which panel software the admin's users live on: the form only
                # offers «validity from first connection» on Marzban.
                "panel_type": panel_data.panel_type,
                "pinned": context["pinned"],
                "users": users,
                **({"metered": context["metered"]} if context["metered"] else {}),
            },
        )


@router.get("/branding", description="Public branding for the login page")
async def get_branding():
    return ResponseModel(
        success=True,
        message="Branding retrieved successfully",
        data=get_public_branding(),
    )


@router.get("/banner/{news_id}", description="Announcement banner image")
async def get_banner(
    news_id: int, current_admin: dict = Depends(get_current_admin)
):
    path = get_banner_path(news_id)
    if not path:
        return JSONResponse(
            status_code=404,
            content={"success": False, "message": "No banner set"},
        )
    return FileResponse(path, media_type=banner_media_type(news_id))


@router.get("/logo", description="Custom login logo (if set)")
async def get_login_logo():
    path = get_logo_path()
    if not path:
        return JSONResponse(
            status_code=404,
            content={"success": False, "message": "No logo set"},
        )
    return FileResponse(path, media_type=logo_media_type())


@router.get("/version", description="Panel version (public)")
async def get_version():
    return ResponseModel(
        success=True,
        message="Version retrieved successfully",
        data={"version": __version__},
    )
