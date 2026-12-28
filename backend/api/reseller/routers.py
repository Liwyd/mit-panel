"""The reseller («نماینده») web panel API.

A reseller logs in as a normal sub-admin; `get_current_reseller` then looks
them up in the reseller tables on every call (never in the JWT), so a revoked
reseller is refused on the very next request with the token they already hold.

Management is scoped to the caller's subtree. Grants and appointments require
direct membership. A member of another
reseller, a plain sub-admin and an id that does not exist are all the same
answer, 404: nothing the caller types can reach an admin that is not theirs.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Path, UploadFile, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from backend.auth.auth import get_current_admin
from backend.bot import bot_requests, reseller
from backend.bot.reseller import MAX_GB, ResellerError
from backend.db.engin import get_db
from backend.schema.output import ResponseModel
from backend.services import get_all_users_from_panel
from backend.utils import reseller_logos
from backend.utils.logger import logger

router = APIRouter(prefix="/reseller", tags=["Reseller"])


# ------------------------------------------------------------------ access


def get_current_reseller(current_admin: dict = Depends(get_current_admin)) -> dict:
    """The active reseller behind this login, from the database."""
    row = None
    if current_admin.get("role") == "admin":
        row = reseller.active_by_username(current_admin["username"])
    if row is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Reseller access required")
    return row


def get_top_level_reseller(me: dict = Depends(get_current_reseller)) -> dict:
    if reseller.parent_of(me["admin_id"]) is not None:
        raise HTTPException(status_code=403, detail="Only level-1 resellers have bot and invoice access")
    return me


def _fail(exc: ResellerError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content=exc.payload())


def _not_found(what: str = "Member") -> JSONResponse:
    return JSONResponse(status_code=404, content={"success": False, "message": f"{what} not found"})


def _ok(message: str, data=None) -> ResponseModel:
    return ResponseModel(success=True, message=message, data=data)


def _json(model: ResponseModel) -> dict:
    return model.model_dump(mode="json")


# ------------------------------------------------------------------ inputs


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MemberCreateInput(_Strict):
    username: str = Field(min_length=3, max_length=50)
    password: str = Field(min_length=8, max_length=100)
    panel: str = Field(min_length=1, max_length=100)
    gb: float = Field(ge=0, le=MAX_GB, description="Initial volume in GB; recorded as a grant")
    telegram_id: int | None = Field(None, ge=1, le=10**13)
    expiry_days: int | None = Field(None, ge=1, le=3650)


class GrantInput(_Strict):
    gb: float = Field(gt=0, le=MAX_GB)


class PasswordInput(_Strict):
    password: str = Field(min_length=8, max_length=100)


class SettingsInput(_Strict):
    brand_name: str | None = Field(None, min_length=1, max_length=reseller.BRAND_MAX)
    theme: Literal["purple", "green", "blue", "gray"] | None = None
    branding_enabled: bool | None = None
    bf_enabled: bool | None = None
    bf_ends_at: str | None = Field(None, max_length=40)
    inherit_occasions: bool | None = None
    card_number: str | None = Field(None, max_length=40)
    card_holder: str | None = Field(None, max_length=reseller.HOLDER_MAX)
    min_gb: float | None = Field(None, gt=0, le=MAX_GB)
    max_gb: float | None = Field(None, gt=0, le=MAX_GB)
    price_per_gb: float | None = Field(None, gt=0, le=reseller.MAX_PRICE)


class CodeInput(_Strict):
    code: str = Field(min_length=3, max_length=24)
    percent: int = Field(ge=1, le=90)


class CodeUpdateInput(_Strict):
    percent: int | None = Field(None, ge=1, le=90)
    enabled: bool | None = None


class PanelsInput(_Strict):
    panels: list[str] = Field(min_length=1, max_length=100)


# ------------------------------------------------------------------ profile


@router.get("/me", description="The reseller's profile, settings, branding, panels and numbers")
def read_me(me: dict = Depends(get_current_reseller)):
    rid = me["admin_id"]
    level = reseller.level_of(rid)
    above = reseller.parent_of(rid)
    parent_brand = None
    if above is not None:
        parent = reseller.get(above) or {}
        parent_brand = parent.get("brand_name") or parent.get("username")
    billing, balance_bytes = reseller.billing_info(rid)
    return _ok("ok", {
        "reseller": {
            "admin_id": rid,
            "username": me["username"],
            "telegram_id": me["telegram_id"],
            "slug": me["slug"],
            "status": me["status"],
            "granted_at": me["granted_at"],
        },
        "settings": reseller.get_settings(rid),
        "branding": reseller.branding_of(me),
        "branding_enabled": bool(me.get("branding_enabled", 1)),
        "bot": {"enabled": bool(me["bot_enabled"]), "username": me["bot_username"]},
        "panels": reseller.allowed_panels(rid),
        "stats": reseller.stats(rid),
        "login_links": reseller.login_links(me["slug"]),
        "main_login_links": reseller.main_login_links(),
        "level": level,
        "can_appoint": level == 1,
        "has_bot_features": level == 1,
        "under_reseller": above is not None,
        "parent_brand": parent_brand,
        "billing": billing,
        "balance_bytes": balance_bytes,
    })


@router.put("/settings", description="Brand name, theme, occasion and the card/price settings")
def update_settings(body: SettingsInput, me: dict = Depends(get_current_reseller)):
    patch = body.model_dump(exclude_unset=True)
    if patch.keys() & {"price_per_gb", "card_number", "card_holder", "min_gb", "max_gb"}:
        get_top_level_reseller(me)
    try:
        return _ok("Settings saved", {
            "settings": reseller.update_settings(me["admin_id"], patch),
            "branding": reseller.branding_of(reseller.get_active(me["admin_id"])),
        })
    except ResellerError as exc:
        return _fail(exc)


@router.post("/logo", description="Upload the brand logo (PNG, JPEG or WebP, up to 512 KB)")
async def upload_logo(file: UploadFile = File(...), me: dict = Depends(get_current_reseller)):
    content = await file.read(reseller_logos.MAX_BYTES + 1)
    try:
        branding = await run_in_threadpool(reseller.set_logo, me["admin_id"], content)
    except reseller_logos.LogoRejected as exc:
        status_code = 413 if "512 KB" in str(exc) else 400
        return JSONResponse(status_code=status_code, content={"success": False, "message": str(exc)})
    except ResellerError as exc:
        return _fail(exc)
    return _ok("Logo saved", {"branding": branding})


@router.delete("/logo", description="Remove the brand logo")
def delete_logo(me: dict = Depends(get_current_reseller)):
    try:
        return _ok("Logo removed", {"branding": reseller.clear_logo(me["admin_id"])})
    except ResellerError as exc:
        return _fail(exc)


# ------------------------------------------------------------------ members


@router.get("/members", description="The reseller's sub-admins (the whole subtree, flat)")
def list_members(me: dict = Depends(get_current_reseller)):
    return _ok("ok", reseller.subtree_members(me["admin_id"]))


@router.post("/members", description="Create a sub-admin on one of the assigned panels")
async def create_member(body: MemberCreateInput, me: dict = Depends(get_current_reseller)):
    try:
        member = await reseller.create_member(
            me["admin_id"], username=body.username, password=body.password, panel=body.panel,
            gb=body.gb, telegram_id=body.telegram_id, expiry_days=body.expiry_days,
        )
    except ResellerError as exc:
        logger.info("reseller %s could not create a member: %s", me["username"], exc.message)
        return _fail(exc)
    logger.info("reseller %s created member %s (%s GB)", me["username"], body.username, body.gb)
    if body.telegram_id:
        # Tell the new owner their login in the reseller's own bot (when it is
        # running): in its own task, so it can neither fail nor delay this answer.
        try:
            from backend.bot.reseller_bots import delivery

            delivery.deliver_new_member_later(
                me["admin_id"], body.telegram_id, username=body.username, password=body.password, gb=body.gb
            )
        except Exception:
            logger.warning("the login of %s could not be queued for delivery", body.username, exc_info=True)
    return JSONResponse(status_code=201, content=_json(_ok("Member created", member)))


@router.post("/members/{admin_id}/grant", description="Give a direct member volume under your billing plan")
async def grant_member(admin_id: int, body: GrantInput, me: dict = Depends(get_current_reseller)):
    try:
        result = await run_in_threadpool(reseller.grant_volume, me["admin_id"], admin_id, body.gb)
    except ResellerError as exc:
        return _fail(exc)
    logger.info("reseller %s granted %s GB to member %s", me["username"], body.gb, result["username"])
    return _ok("Volume added", result)


@router.post("/members/{admin_id}/lock", description="Lock a member out of the panel")
async def lock_member(admin_id: int, me: dict = Depends(get_current_reseller)):
    try:
        await reseller.lock_member(me["admin_id"], admin_id)
    except ResellerError as exc:
        return _fail(exc)
    return _ok("Member locked")


@router.post("/members/{admin_id}/unlock", description="Lift a lock you put on a member")
async def unlock_member(admin_id: int, me: dict = Depends(get_current_reseller)):
    try:
        await reseller.unlock_member(me["admin_id"], admin_id)
    except ResellerError as exc:
        return _fail(exc)
    return _ok("Member unlocked")


@router.post("/members/{admin_id}/enable", description="Enable a member")
def enable_member(admin_id: int, me: dict = Depends(get_current_reseller)):
    try:
        reseller.set_member_active(me["admin_id"], admin_id, True)
    except ResellerError as exc:
        return _fail(exc)
    return _ok("Member enabled")


@router.post("/members/{admin_id}/disable", description="Disable a member")
def disable_member(admin_id: int, me: dict = Depends(get_current_reseller)):
    try:
        reseller.set_member_active(me["admin_id"], admin_id, False)
    except ResellerError as exc:
        return _fail(exc)
    return _ok("Member disabled")


@router.post("/members/{admin_id}/password", description="Set a new password for a member")
async def reset_password(admin_id: int, body: PasswordInput, me: dict = Depends(get_current_reseller)):
    try:
        await reseller.reset_member_password(me["admin_id"], admin_id, body.password)
    except ResellerError as exc:
        return _fail(exc)
    logger.info("reseller %s reset the password of member %s", me["username"], admin_id)
    return _ok("Password changed")


@router.post("/members/{admin_id}/promote", description="Make one of your direct members a reseller under you")
def promote_member(admin_id: int, body: PanelsInput, me: dict = Depends(get_current_reseller)):
    try:
        reseller.appoint(me["admin_id"], admin_id, body.panels)
    except ResellerError as exc:
        return _fail(exc)
    logger.info("reseller %s appointed member %s", me["username"], admin_id)
    return _ok("Member promoted")


@router.post("/members/{admin_id}/demote", description="End a direct sub-reseller; their members come to you")
async def demote_member(admin_id: int, me: dict = Depends(get_current_reseller)):
    try:
        direct = reseller.member_of(me["admin_id"], admin_id)
        if direct is None:
            if reseller.in_subtree(me["admin_id"], admin_id):
                raise ResellerError("forbidden", "Only your own direct admins can be demoted")
            raise ResellerError("not_found", "No such member")
        await reseller.demote(admin_id, by=me["admin_id"])
    except ResellerError as exc:
        return _fail(exc)
    logger.info("reseller %s demoted sub-reseller %s", me["username"], admin_id)
    return _ok("Reseller demoted")


@router.get("/members/{admin_id}/users", description="A member's users (read only)")
async def member_users(
    admin_id: int, db: Session = Depends(get_db), me: dict = Depends(get_current_reseller)
):
    member = await run_in_threadpool(reseller.subtree_member, me["admin_id"], admin_id)
    if member is None:
        return _not_found()
    result = await get_all_users_from_panel(admin_username=member["username"], db=db)
    if not isinstance(result, tuple):
        return JSONResponse(status_code=404, content={"success": False, "message": "No users found"})
    response, users = result
    if not response.success:
        return JSONResponse(status_code=502, content={"success": False, "message": response.message})
    return _ok("ok", users)


# ------------------------------------------------------------------ discount codes


@router.get("/codes", description="The reseller's discount codes")
def list_codes(me: dict = Depends(get_top_level_reseller)):
    return _ok("ok", reseller.list_codes(me["admin_id"]))


@router.post("/codes", description="Create a discount code")
def create_code(body: CodeInput, me: dict = Depends(get_top_level_reseller)):
    try:
        created = reseller.add_code(me["admin_id"], body.code, body.percent)
    except ResellerError as exc:
        return _fail(exc)
    return JSONResponse(status_code=201, content=_json(_ok("Code created", created)))


@router.put("/codes/{code}", description="Change a code's percent or switch it on/off")
def update_code(code: str, body: CodeUpdateInput, me: dict = Depends(get_top_level_reseller)):
    try:
        return _ok("Code updated", reseller.update_code(
            me["admin_id"], code, percent=body.percent, enabled=body.enabled))
    except ResellerError as exc:
        return _fail(exc)


@router.delete("/codes/{code}", description="Delete a discount code")
def delete_code(code: str, me: dict = Depends(get_top_level_reseller)):
    try:
        reseller.delete_code(me["admin_id"], code)
    except ResellerError as exc:
        return _fail(exc)
    return _ok("Code deleted")


# ------------------------------------------------------------------ invoices


@router.get("/invoices", description="The weekly invoices the superadmin sent you")
def list_invoices(me: dict = Depends(get_top_level_reseller)):
    return _ok("ok", reseller.invoices_for(me["telegram_id"], me["username"]))


# ------------------------------------------------------------------ mit-seller bot requests


@router.get("/bot-requests", description="Your members' bot requests that wait for your approval")
def list_bot_requests(me: dict = Depends(get_current_reseller)):
    return _ok("ok", [bot_requests.describe(me, req) for req in bot_requests.pending_for(me["admin_id"])])


@router.post(
    "/bot-requests/{request_id}/approve",
    description="Pass a member's bot request to the next reviewer",
)
async def approve_bot_request(
    request_id: int = Path(ge=1, le=2**62), me: dict = Depends(get_current_reseller)
):
    # Resolved against THIS reseller only: another reseller's request, an
    # ordinary buyer's and one already handled all answer the same 404.
    if not await bot_requests.approve(me["admin_id"], request_id):
        return _not_found("Request")
    logger.info("reseller %s approved bot request %s", me["username"], request_id)
    return _ok("Request sent on")


@router.post("/bot-requests/{request_id}/reject", description="Reject a member's bot request")
async def reject_bot_request(
    request_id: int = Path(ge=1, le=2**62), me: dict = Depends(get_current_reseller)
):
    if not await bot_requests.reject(me["admin_id"], request_id):
        return _not_found("Request")
    logger.info("reseller %s rejected bot request %s", me["username"], request_id)
    return _ok("Request rejected")
