from fastapi import APIRouter, Depends, HTTPException, Query, status, UploadFile, File, Form
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, FileResponse
from starlette.background import BackgroundTask
from sqlalchemy.orm import Session
import os
import re
import threading
import time
from datetime import date
from pydantic import BaseModel, Field

from backend.schema.output import (
    ResponseModel,
    AdminOutput,
    PanelOutput,
    ServerOutput,
    ServerCreatedOutput,
)
from backend.schema._input import (
    AdminInput,
    AdminUpdateInput,
    PanelInput,
    NewsInput,
    ServerInput,
    ServerReorderInput,
    SettingsInput,
    NodeNamesInput,
)
from backend.db import crud
from backend.db.engin import get_db
from backend.services import create_new_panel, update_a_panel
from backend.services.marzban.api import APIService as MarzbanAPI
from backend.utils.logger import logger, get_10_logs
from backend.utils.backup import create_consistent_sqlite_backup, create_database_backup_zip
from backend.auth.auth import get_current_superadmin
from backend.utils.system import get_system_info
from backend.utils.marzban_overview import PERIODS, build_marzban_overview
from backend.utils.settings_store import (
    get_settings,
    update_settings,
    save_logo,
    get_node_names,
    set_panel_node_names,
)
from backend.bot.consumption_ledger import BillingDeferred
from backend.utils.banners import save_banner, delete_banner, get_banner_path
from backend.utils.telegram import backup_status, send_backup_to_telegram
from backend.utils.servers import server_status
from backend.services.monitoring import commands as mon_commands, ingest as mon_ingest, store as mon_store

router = APIRouter(prefix="/superadmin", tags=["superadmin"])
SUPERADMIN_DB_PATH = "/app/data/mitpanel.db"
_BACKUP_DOWNLOAD_SLOT = threading.Lock()


def _remove_backup_file(path: str) -> None:
    """Remove a temporary download snapshot after the response is sent."""
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except OSError:
        logger.warning("Failed to remove temporary database backup")


def _build_profit_report(months: int) -> dict:
    from backend.bot import db as bot_db, profit

    bot_db.init_db()
    report = profit.monthly_report(months)
    return {**report, "black_friday": profit.black_friday_summary()}


def _with_metered(rows: list[AdminOutput]) -> list[AdminOutput]:
    """Mark usage-billed («ادمین ویژه») admins: one query for the whole list."""
    from backend.bot import metering

    try:
        ids = {acct["admin_id"] for acct in metering.enabled_accounts()}
    except Exception:
        return rows
    for row in rows:
        row.metered = row.id in ids
    return rows


@router.get("/profit", description="Monthly revenue, cost and profit from the sales ledger")
async def get_profit_report(
    months: int = Query(6, ge=1, le=24),
    admin: dict = Depends(get_current_superadmin),
):
    # Read-only. A broken ledger must not take the dashboard down with it.
    try:
        data = await run_in_threadpool(_build_profit_report, months)
    except Exception:
        logger.exception("Profit report failed")
        return ResponseModel(success=False, message="Profit report is unavailable")
    return ResponseModel(success=True, message="ok", data=data)


def _build_profit_overview(months: int, month: str | None) -> dict:
    from backend.bot import db as bot_db, profit

    bot_db.init_db()
    return profit.overview(months, month)


@router.get(
    "/profit/overview",
    description="Everything the profit page shows: months, one month in depth, receivables",
)
async def get_profit_overview(
    months: int = Query(12, ge=1, le=24),
    month: str | None = Query(None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
    admin: dict = Depends(get_current_superadmin),
):
    # Read-only. Sections that fail come back null; a total failure must not
    # take the page down with it.
    try:
        data = await run_in_threadpool(_build_profit_overview, months, month)
    except Exception:
        logger.exception("Profit overview failed")
        return ResponseModel(success=False, message="Profit overview is unavailable")
    return ResponseModel(success=True, message="ok", data=data)


class ProfitCostEntry(BaseModel):
    start_date: date
    cost_per_gb: float = Field(ge=0, le=1_000_000, allow_inf_nan=False)


class ProfitCostHistory(BaseModel):
    history: list[ProfitCostEntry]


@router.get("/profit/cost-history")
async def get_profit_cost_history(admin: dict = Depends(get_current_superadmin)):
    from backend.bot import profit

    return ResponseModel(success=True, message="ok", data={
        "history": profit.cost_history(), "baseline_cost_per_gb": profit._legacy_cost(),
    })


@router.put("/profit/cost-history")
async def put_profit_cost_history(
    payload: ProfitCostHistory, admin: dict = Depends(get_current_superadmin)
):
    from backend.bot import profit

    if len({entry.start_date for entry in payload.history}) != len(payload.history):
        raise HTTPException(status_code=422, detail="Duplicate start dates")
    history = [
        {"start_date": entry.start_date.isoformat(), "cost_per_gb": entry.cost_per_gb}
        for entry in sorted(payload.history, key=lambda entry: entry.start_date)
    ]
    update_settings({"cost_per_gb_history": history})
    return ResponseModel(success=True, message="ok", data={
        "history": profit.cost_history(), "baseline_cost_per_gb": profit._legacy_cost(),
    })


_CUSTOMERS_TTL = 60
_CUSTOMERS_CACHE: dict[tuple, tuple[float, dict]] = {}
_MONTH_PARAM = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _build_customers(month: str | None, compare: str | None) -> dict:
    from backend.bot import db as bot_db, customers

    bot_db.init_db()
    return customers.report(month, compare)


@router.get(
    "/customers",
    description="Customer performance and retention: a month against another, per customer",
)
async def get_customers_report(
    month: str | None = Query(None),
    compare: str | None = Query(None),
    admin: dict = Depends(get_current_superadmin),
):
    from datetime import datetime
    from backend.bot import customers
    from backend.bot.sales import TEHRAN

    for value in (month, compare):
        if value is not None and not _MONTH_PARAM.match(value):
            raise HTTPException(status_code=400, detail="Month must look like 1405-09")
    # One computation per (months, threshold, hour) a minute: the page's month
    # switches and refreshes should not each fold the whole ledger.
    now = time.monotonic()
    key = (month, compare, customers.threshold(), datetime.now(TEHRAN).strftime("%Y%m%d%H"))
    cached = _CUSTOMERS_CACHE.get(key)
    if cached and now - cached[0] < _CUSTOMERS_TTL:
        return ResponseModel(success=True, message="ok", data=cached[1])
    try:
        data = await run_in_threadpool(_build_customers, month, compare)
    except customers.ReportRequestError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        logger.exception("Customer report failed")
        return ResponseModel(success=False, message="Customer report is unavailable")
    for stale in [k for k, (at, _) in _CUSTOMERS_CACHE.items() if now - at >= _CUSTOMERS_TTL]:
        del _CUSTOMERS_CACHE[stale]
    _CUSTOMERS_CACHE[key] = (now, data)
    return ResponseModel(success=True, message="ok", data=data)


@router.get("/admins", description="Get all admins")
async def get_admins(
    db: Session = Depends(get_db), current_admin: dict = Depends(get_current_superadmin)
):
    all_admins = crud.get_all_admins(db)
    return ResponseModel(
        success=True,
        message="Admins retrieved successfully",
        data=_with_metered([AdminOutput.from_orm(admin) for admin in all_admins]),
    )


@router.post("/admin", description="create a new admin", response_model=ResponseModel)
async def create_admin(
    admin_input: AdminInput,
    db: Session = Depends(get_db),
    admin: dict = Depends(get_current_superadmin),
):
    if crud.admin_username_exists(db, admin_input.username):
        logger.warning(
            f"Attempt to create admin with duplicate username: {admin_input.username}"
        )
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "success": False,
                "message": "Admin with this username already exists",
            },
        )

    crud.add_admin(db, admin_input)
    logger.info(f"New admin created: {admin_input.username}")
    return ResponseModel(
        success=True,
        message="Admin created successfully",
    )


@router.put("/admin/{admin_id}", response_model=ResponseModel)
async def update_admin(
    admin_id: int,
    admin_input: AdminUpdateInput,
    db: Session = Depends(get_db),
    admin: dict = Depends(get_current_superadmin),
):
    target = crud.get_admin_by_username(db, admin_input.username)
    if not target:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={
                "success": False,
                "message": "Admin not found",
            },
        )

    # While locked, MIT Panel's login hash belongs to the lock. A panel
    # password change from here is the supported way out: update_admin_values
    # writes the new hash, so the lock row is dropped rather than left to keep
    # blocking a password the superadmin just set on purpose. Touching only
    # marzban_password leaves the lock alone — the local hash is unchanged.
    from backend.bot import db as bot_db

    was_locked = bot_db.get_admin_lock(target.username) is not None
    password_changed = bool(admin_input.password)

    try:
        update_admin = crud.update_admin_values(db, admin_id, admin_input)
    except BillingDeferred as exc:
        return JSONResponse(status_code=409, content={"success": False, "message": str(exc)})
    if update_admin:
        if was_locked and password_changed:
            bot_db.delete_admin_lock(target.username)
            logger.info(
                f"Locked admin {admin_input.username} unlocked via password change"
            )
        return ResponseModel(
            success=True,
            message="Admin updated successfully",
        )


@router.delete("/admin/{admin_id}", response_model=ResponseModel)
async def delete_admin(
    admin_id: int,
    db: Session = Depends(get_db),
    admin: dict = Depends(get_current_superadmin),
):
    try:
        remove_admin = crud.remove_admin(db, admin_id)
    except BillingDeferred as exc:
        return JSONResponse(status_code=409, content={"success": False, "message": str(exc)})
    if not remove_admin:
        logger.warning(f"Attempt to delete non-existent admin with id: {admin_id}")
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={
                "success": False,
                "message": "Admin not found",
            },
        )
    logger.info(f"Admin deleted with id: {admin_id}")
    return ResponseModel(
        success=True,
        message="Admin deleted successfully",
    )


@router.patch("/admin/{admin_id}/status", response_model=ResponseModel)
async def toggle_admin_status(
    admin_id: int,
    db: Session = Depends(get_db),
    admin: dict = Depends(get_current_superadmin),
):
    status_changed = crud.change_admin_status(db, admin_id)
    if not status_changed:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={
                "success": False,
                "message": "Admin not found",
            },
        )
    return ResponseModel(
        success=True,
        message="Admin status changed successfully",
    )


@router.get("/panels", description="Get all panels")
async def get_panels(
    db: Session = Depends(get_db), current_admin: dict = Depends(get_current_superadmin)
):
    all_panels = crud.get_all_panels(db)
    return ResponseModel(
        success=True,
        message="Panels retrieved successfully",
        data=[PanelOutput.from_orm(panel) for panel in all_panels],
    )


@router.post("/panel", description="add a new panel", response_model=ResponseModel)
async def create_panel(
    panel_input: PanelInput,
    db: Session = Depends(get_db),
    admin: dict = Depends(get_current_superadmin),
):
    if crud.get_panel_by_name(db, panel_input.name):
        logger.warning(
            f"Attempt to create panel with duplicate name: {panel_input.name}"
        )
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "success": False,
                "message": "Panel with this name already exists",
            },
        )

    connection = await create_new_panel(db, panel_input)
    if not connection:
        logger.error(
            f"Failed to connect to panel: {panel_input.name} at {panel_input.url}"
        )
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={
                "success": False,
                "message": "Failed to connect to the panel with provided credentials",
            },
        )

    crud.add_panel(db, panel_input)
    logger.info(f"New panel created: {panel_input.name}")
    return ResponseModel(
        success=True,
        message="Panel created successfully",
    )


@router.put("/panel/{panel_id}", response_model=ResponseModel)
async def update_panel(
    panel_id: int,
    panel_input: PanelInput,
    db: Session = Depends(get_db),
    admin: dict = Depends(get_current_superadmin),
):
    if not crud.get_panel_by_id(db, panel_id):
        logger.warning(f"Attempt to update non-existent panel with id: {panel_id}")
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={
                "success": False,
                "message": "Panel not found",
            },
        )
    connection = await update_a_panel(db, panel_input)
    if not connection:
        logger.error(
            f"Failed to connect to panel: {panel_input.name} at {panel_input.url} during update"
        )
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={
                "success": False,
                "message": "Failed to connect to the panel with provided credentials",
            },
        )

    crud.update_panel_values(db, panel_id, panel_input)
    logger.info(f"Panel updated with id: {panel_id} ({panel_input.name})")
    return ResponseModel(
        success=True,
        message="Panel updated successfully",
    )


@router.delete("/panel/{panel_id}", response_model=ResponseModel)
async def delete_panel(
    panel_id: int,
    db: Session = Depends(get_db),
    admin: dict = Depends(get_current_superadmin),
):
    remove_panel = crud.remove_panel(db, panel_id)
    if not remove_panel:
        logger.warning(f"Attempt to delete non-existent panel with id: {panel_id}")
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={
                "success": False,
                "message": "Panel not found",
            },
        )
    logger.info(f"Panel deleted with id: {panel_id}")
    return ResponseModel(
        success=True,
        message="Panel deleted successfully",
    )


@router.patch("/panel/{panel_id}/status", response_model=ResponseModel)
async def toggle_panel_status(
    panel_id: int,
    db: Session = Depends(get_db),
    admin: dict = Depends(get_current_superadmin),
):
    status_changed = crud.change_panel_status(db, panel_id)
    if not status_changed:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={
                "success": False,
                "message": "Panel not found",
            },
        )
    return ResponseModel(
        success=True,
        message="Panel status changed successfully",
    )


@router.get("/panel/{panel_name}/inbounds")
async def get_panel_inbounds(
    panel_name: str,
    db: Session = Depends(get_db),
    admin: dict = Depends(get_current_superadmin),
):
    """Get available inbounds for a Marzban panel"""
    panel = crud.get_panel_by_name(db, panel_name)
    if not panel:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={
                "success": False,
                "message": "Panel not found",
            },
        )

    if panel.panel_type != "marzban":
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={
                "success": False,
                "message": "Only Marzban panels support inbound selection",
            },
        )

    try:
        api_service = MarzbanAPI(
            url=panel.url,
            username=panel.username,
            password=panel.password,
        )
        inbounds = await api_service.get_inbounds()
        return ResponseModel(
            success=True, message="Inbounds retrieved successfully", data=inbounds
        )
    except Exception as e:
        logger.error(f"Failed to fetch inbounds from panel {panel_name}: {str(e)}")
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "success": False,
                "message": f"Failed to fetch inbounds: {str(e)}",
            },
        )


@router.get("/backup", description="Download a passwordless SQLite snapshot or ZIP database backup")
async def download_backup(admin: dict = Depends(get_current_superadmin), format: str = "db"):
    """Download a passwordless consistent SQLite snapshot, never the live database file."""
    db_path = SUPERADMIN_DB_PATH
    if not os.path.isfile(db_path):
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={
                "success": False,
                "message": "Database file not found",
            },
        )

    try:
        if format not in ("db", "zip"):
            raise HTTPException(status_code=400, detail="Unknown backup format")
        compressed = format == "zip"
        create_snapshot = create_database_backup_zip if compressed else create_consistent_sqlite_backup
        if not _BACKUP_DOWNLOAD_SLOT.acquire(blocking=False):
            raise HTTPException(status_code=429, detail="A database backup is already being generated")
        try:
            backup_path = await run_in_threadpool(create_snapshot, db_path)
        finally:
            _BACKUP_DOWNLOAD_SLOT.release()
        try:
            response = FileResponse(
                path=backup_path,
                filename="mitpanel-backup.zip" if compressed else "mitpanel.db",
                media_type="application/zip" if compressed else "application/octet-stream",
                headers={"Cache-Control": "no-store"},
                background=BackgroundTask(_remove_backup_file, backup_path),
            )
        except Exception:
            _remove_backup_file(backup_path)
            raise
        return response
    except HTTPException:
        raise
    except FileNotFoundError:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={
                "success": False,
                "message": "Database file not found",
            },
        )
    except Exception:
        logger.exception("Failed to create database backup download")
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "success": False,
                "message": "Failed to create database backup",
            },
        )


@router.post("/restore", description="Direct live database replacement is disabled")
async def restore_backup(admin: dict = Depends(get_current_superadmin)):
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={"success": False, "message": "Use the terminal recovery installer to import a backup before starting the panel"},
    )


@router.get("/logs", description="Get application logs")
async def get_logs(admin: dict = Depends(get_current_superadmin)):
    """Get the last 10 application logs"""
    try:
        logs = get_10_logs()
        return ResponseModel(
            success=True,
            message="Logs retrieved successfully",
            data=logs,
        )
    except Exception as e:
        logger.error(f"Failed to retrieve logs: {str(e)}")
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "success": False,
                "message": f"Failed to retrieve logs: {str(e)}",
            },
        )


@router.get("/news", description="Get news")
async def get_news(
    db: Session = Depends(get_db), admin: dict = Depends(get_current_superadmin)
):
    """Get the news"""
    try:
        news = crud.get_news(db)
        return ResponseModel(
            success=True,
            message="News retrieved successfully",
            data=list(
                map(
                    lambda x: {
                        "id": x.id,
                        "message": x.message,
                        "created_at": x.created_at,
                        "has_banner": get_banner_path(x.id) is not None,
                    },
                    news,
                )
            ),
        )
    except Exception as e:
        logger.error(f"Failed to retrieve news: {str(e)}")
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "success": False,
                "message": f"Failed to retrieve news: {str(e)}",
            },
        )


@router.post("/news", description="Add news", response_model=ResponseModel)
async def add_news(
    message: str | None = Form(None, max_length=250),
    image: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    admin: dict = Depends(get_current_superadmin),
):
    """Add news: a message, a banner image, or both - at least one is required."""
    text = (message or "").strip() or None

    image_bytes: bytes | None = None
    if image is not None and image.filename:
        image_bytes = await image.read()
        if image_bytes and not (image.content_type or "").startswith("image/"):
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={"success": False, "message": "Only image files are allowed"},
            )

    if not text and not image_bytes:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={
                "success": False,
                "message": "Add a message, a banner image, or both",
            },
        )

    try:
        news = crud.add_news(db, text)
        if image_bytes:
            save_banner(news.id, image_bytes)
        return ResponseModel(
            success=True,
            message="News added successfully",
        )
    except Exception as e:
        logger.error(f"Failed to add news: {str(e)}")
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "success": False,
                "message": f"Failed to add news: {str(e)}",
            },
        )


@router.delete(
    "/news/{news_id}", description="Delete news", response_model=ResponseModel
)
async def delete_news(
    news_id: int,
    db: Session = Depends(get_db),
    admin: dict = Depends(get_current_superadmin),
):
    """Delete news by ID"""
    try:
        news = db.query(crud.News).filter(crud.News.id == news_id).first()
        if not news:
            return JSONResponse(
                status_code=status.HTTP_404_NOT_FOUND,
                content={
                    "success": False,
                    "message": "News not found",
                },
            )
        db.delete(news)
        db.commit()
        delete_banner(news_id)
        return ResponseModel(
            success=True,
            message="News deleted successfully",
        )
    except Exception as e:
        logger.error(f"Failed to delete news: {str(e)}")
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "success": False,
                "message": f"Failed to delete news: {str(e)}",
            },
        )


@router.get("/system", description="Get system information")
async def get_system_info_endpoint(
    db: Session = Depends(get_db), current_admin: dict = Depends(get_current_superadmin)
):

    system_info = get_system_info()
    return JSONResponse(content={"success": True, "data": system_info})


@router.get("/marzban/overview", description="Aggregated Marzban stats for the dashboard")
async def get_marzban_overview(
    period: str = "1d",
    refresh: bool = False,
    include_admins: bool = False,
    db: Session = Depends(get_db),
    current_admin: dict = Depends(get_current_superadmin),
):
    """User counts, lifetime traffic, host CPU/RAM and per-node usage for the
    first active Marzban panel. Failures degrade to an empty payload rather
    than an error so one unreachable panel never blanks the dashboard."""
    if period not in PERIODS:
        period = "1d"

    panel = next(
        (
            p
            for p in crud.get_all_panels(db)
            if p.panel_type == "marzban" and p.is_active
        ),
        None,
    )

    if not panel:
        return ResponseModel(
            success=True,
            message="No active Marzban panel configured",
            data=None,
        )

    try:
        api_service = MarzbanAPI(
            url=panel.url,
            username=panel.username,
            password=panel.password,
        )
        data = await build_marzban_overview(api_service, panel.name, period, force=refresh)

        if include_admins:
            try:
                marzban_admins = await api_service.get_admins()
                marzban_usernames = {a["username"] for a in marzban_admins if a.get("username")}
                mit_usernames = {a.username for a in crud.get_all_admins(db)}
                data["admins"] = {
                    "mit": len(mit_usernames),
                    "marzban_only": len(marzban_usernames - mit_usernames),
                }
            except Exception as e:
                logger.warning(f"Failed to compute admin ratio from {panel.name}: {str(e)}")
                data["admins"] = None

        return ResponseModel(
            success=True,
            message="Marzban overview retrieved successfully",
            data=data,
        )
    except Exception as e:
        logger.error(f"Failed to build Marzban overview from {panel.name}: {str(e)}")
        return ResponseModel(
            success=True,
            message=f"Marzban is unreachable: {str(e)}",
            data=None,
        )


def _server_to_output(server) -> ServerOutput:
    return ServerOutput(
        id=server.id,
        name=server.name,
        status=server_status(server),
        last_seen_at=server.last_seen_at,
        cpu_percent=server.cpu_percent,
        cpu_cores=server.cpu_cores,
        ram_used=server.ram_used,
        ram_total=server.ram_total,
        swap_used=server.swap_used,
        swap_total=server.swap_total,
        disk_used=server.disk_used,
        disk_total=server.disk_total,
    )


@router.get("/servers", description="Get all monitored servers")
async def get_servers(
    db: Session = Depends(get_db), current_admin: dict = Depends(get_current_superadmin)
):
    servers = crud.get_all_servers(db)
    return ResponseModel(
        success=True,
        message="Servers retrieved successfully",
        data=[_server_to_output(s) for s in servers],
    )


@router.post("/servers", description="Add a server to monitor")
async def create_server(
    server_input: ServerInput,
    db: Session = Depends(get_db),
    admin: dict = Depends(get_current_superadmin),
):
    if any(s.name == server_input.name for s in crud.get_all_servers(db)):
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"success": False, "message": "A server with this name already exists"},
        )

    server = crud.add_server(db, server_input.name)
    logger.info(f"New monitored server added: {server.name}")
    return ResponseModel(
        success=True,
        message="Server added successfully",
        data=ServerCreatedOutput(id=server.id, name=server.name, token=server.token),
    )


@router.put("/servers/reorder", description="Set the display order of monitored servers")
async def reorder_servers(
    reorder_input: ServerReorderInput,
    db: Session = Depends(get_db),
    admin: dict = Depends(get_current_superadmin),
):
    if not crud.reorder_servers(db, reorder_input.ordered_ids):
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"success": False, "message": "ordered_ids must list every existing server exactly once"},
        )
    return ResponseModel(success=True, message="Server order updated")


@router.put("/servers/{server_id}", description="Rename a monitored server")
async def rename_server(
    server_id: int,
    server_input: ServerInput,
    db: Session = Depends(get_db),
    admin: dict = Depends(get_current_superadmin),
):
    if not crud.rename_server(db, server_id, server_input.name):
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"success": False, "message": "Server not found"},
        )
    return ResponseModel(success=True, message="Server renamed successfully")


@router.delete("/servers/{server_id}", description="Stop monitoring a server")
async def delete_server(
    server_id: int,
    db: Session = Depends(get_db),
    admin: dict = Depends(get_current_superadmin),
):
    if not crud.remove_server(db, server_id):
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"success": False, "message": "Server not found"},
        )
    # Its monitoring history goes with it. The server is already gone, so a
    # failure here must not turn into an error for the caller.
    mon_ingest.forget(server_id)
    try:
        await run_in_threadpool(mon_store.purge_server, server_id)
    except Exception:
        logger.exception(f"Could not remove the monitoring data of server #{server_id}")
    return ResponseModel(success=True, message="Server removed successfully")


@router.post("/servers/{server_id}/reboot", description="Queue a reboot for a server")
async def reboot_server(
    server_id: int,
    db: Session = Depends(get_db),
    admin: dict = Depends(get_current_superadmin),
):
    if crud.get_server_by_id(db, server_id) is None:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"success": False, "message": "Server not found"},
        )
    # The audit row first, then the legacy flag: a v2 agent takes the reboot
    # as a command, a v1 agent as the flag, and whichever beat comes first
    # must find both in place (docs/monitoring.md section 1.3).
    try:
        def _audit():
            with mon_store.connect() as conn:
                mon_commands.request_reboot(conn, server_id, admin.get("username"), mon_store.now())
        await run_in_threadpool(_audit)
    except Exception:
        logger.exception(f"Could not record the reboot command of server #{server_id}")
    crud.request_server_reboot(db, server_id)
    logger.info(f"Reboot requested for server #{server_id} by {admin.get('username')}")
    return ResponseModel(
        success=True,
        message="Reboot queued - it will run on the server's next check-in",
    )


def _marzban_panels(db: Session):
    return [p for p in crud.get_all_panels(db) if p.panel_type == "marzban"]


@router.get("/node-names", description="Marzban nodes and the names admins see for them")
async def get_marzban_node_names(
    db: Session = Depends(get_db),
    admin: dict = Depends(get_current_superadmin),
):
    """Every Marzban panel with its nodes (the main server first) and the
    custom name of each, if any. A panel that can't be read still comes back,
    with the nodes that have a saved name, so they can still be edited."""
    saved = get_node_names()
    result = []
    for panel in _marzban_panels(db):
        names = saved.get(str(panel.id), {})
        nodes = [{"key": "master", "marzban_name": "Master"}]
        reachable = True
        if panel.is_active:
            try:
                api_service = MarzbanAPI(url=panel.url, username=panel.username, password=panel.password)
                for node in await api_service.get_nodes_status():
                    if node.get("id") is not None:
                        nodes.append({"key": str(node["id"]), "marzban_name": node.get("name") or f"Node {node['id']}"})
            except Exception as e:
                reachable = False
                logger.warning(f"Node names: could not read nodes of {panel.name}: {e}")
        else:
            reachable = False
        known = {n["key"] for n in nodes}
        nodes += [{"key": key, "marzban_name": f"Node {key}"} for key in names if key not in known]
        for node in nodes:
            node["name"] = names.get(node["key"], "")
        result.append({"panel_id": panel.id, "panel_name": panel.name, "reachable": reachable, "nodes": nodes})
    return ResponseModel(success=True, message="Node names retrieved successfully", data=result)


@router.put("/node-names/{panel_id}", description="Set the names admins see for a panel's nodes")
async def update_marzban_node_names(
    panel_id: int,
    payload: NodeNamesInput,
    db: Session = Depends(get_db),
    admin: dict = Depends(get_current_superadmin),
):
    if not any(p.id == panel_id for p in _marzban_panels(db)):
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"success": False, "message": "Marzban panel not found"},
        )
    names = set_panel_node_names(panel_id, payload.names)
    logger.info(f"Node names updated for panel #{panel_id}")
    return ResponseModel(success=True, message="Node names saved", data=names)


@router.get("/settings", description="Get panel settings")
async def get_panel_settings(admin: dict = Depends(get_current_superadmin)):
    from backend.bot import profit

    return ResponseModel(
        success=True,
        message="Settings retrieved successfully",
        data={**get_settings(), "cost_per_gb": profit.cost_per_gb(),
              "fixed_monthly_cost": profit.fixed_monthly_cost()},
    )


@router.put("/settings", description="Update panel settings", response_model=ResponseModel)
async def update_panel_settings(
    payload: SettingsInput,
    admin: dict = Depends(get_current_superadmin),
):
    from backend.bot import profit
    from backend.bot.sales import TEHRAN
    from datetime import datetime

    patch = payload.model_dump(exclude_unset=True)
    requested_cost = patch.pop("cost_per_gb", None)
    if requested_cost is not None and requested_cost != profit.cost_per_gb():
        # Older clients submit a single current price. Preserve the baseline
        # and all other dates when recording their change.
        today = datetime.now(TEHRAN).date().isoformat()
        history = [entry for entry in profit.cost_history() if entry["start_date"] != today]
        history.append({"start_date": today, "cost_per_gb": requested_cost})
        patch["cost_per_gb_history"] = sorted(history, key=lambda entry: entry["start_date"])
    requested_fixed = patch.pop("fixed_monthly_cost", None)
    if requested_fixed is not None and requested_fixed != profit.fixed_monthly_cost():
        # Preserve the old monthly value as the baseline for past months.
        current_month = profit.current_month_key()
        history = [entry for entry in profit.fixed_cost_history() if entry["start_month"] != current_month]
        history.append({"start_month": current_month, "amount": requested_fixed})
        patch["fixed_monthly_cost_history"] = sorted(history, key=lambda entry: entry["start_month"])
    data = update_settings(patch) if patch else get_settings()
    logger.info("Panel settings updated")
    return ResponseModel(
        success=True,
        message="Settings updated successfully",
        data={**data, "cost_per_gb": profit.cost_per_gb(),
              "fixed_monthly_cost": profit.fixed_monthly_cost()},
    )


@router.post(
    "/settings/logo", description="Upload login logo", response_model=ResponseModel
)
async def upload_login_logo(
    file: UploadFile = File(...),
    admin: dict = Depends(get_current_superadmin),
):
    content = await file.read()
    if not content or not (file.content_type or "").startswith("image/"):
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"success": False, "message": "Only image files are allowed"},
        )
    save_logo(content)
    logger.info("Login logo updated")
    return ResponseModel(success=True, message="Logo updated successfully")


@router.post(
    "/settings/telegram/test",
    description="Send a test backup to Telegram",
    response_model=ResponseModel,
)
async def test_telegram_backup(admin: dict = Depends(get_current_superadmin)):
    ok, message = await send_backup_to_telegram()
    if ok:
        return ResponseModel(success=True, message=message)
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content={"success": False, "message": message},
    )


@router.get("/settings/telegram/status", response_model=ResponseModel)
async def telegram_backup_status(admin: dict = Depends(get_current_superadmin)):
    return ResponseModel(success=True, message="Backup status", data=backup_status())


@router.get("/settings/bot", description="Get top-up bot settings")
async def get_bot_settings(admin: dict = Depends(get_current_superadmin)):
    settings = get_settings()
    bot_data = {
        "bot_enabled": settings.get("bot_enabled", False),
        "bot_token": settings.get("bot_token", ""),
        "bot_superadmin_ids": settings.get("bot_superadmin_ids", ""),
        "bot_media_dir": settings.get("bot_media_dir", "data/bot_media"),
        "bot_min_gb": settings.get("bot_min_gb", 200.0),
        "bot_max_gb": settings.get("bot_max_gb", 10000.0),
    }
    return ResponseModel(
        success=True,
        message="Bot settings retrieved successfully",
        data=bot_data,
    )


@router.put("/settings/bot", description="Update top-up bot settings", response_model=ResponseModel)
async def update_bot_settings(
    payload: SettingsInput,
    admin: dict = Depends(get_current_superadmin),
):
    patch = payload.model_dump(exclude_unset=True)
    allowed = {"bot_enabled", "bot_token", "bot_superadmin_ids", "bot_media_dir", "bot_min_gb", "bot_max_gb"}
    bot_patch = {k: v for k, v in patch.items() if k in allowed}

    if bot_patch:
        update_settings(bot_patch)

    logger.info("Bot settings updated")
    return ResponseModel(
        success=True,
        message="Bot settings saved. Restart the panel for changes to take effect.",
        data=get_settings(),
    )
