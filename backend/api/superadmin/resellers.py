"""Superadmin API for the reseller («نماینده») tier.

List the resellers with their members, attach an existing sub-admin to one,
detach it, and revoke a reseller. The rules live in backend.bot.reseller and
are the same ones the bot's buttons use; promoting someone stays in the bot
(it needs the BotFather token conversation).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from backend.auth.auth import get_current_superadmin
from backend.bot import reseller
from backend.bot.reseller import ResellerError
from backend.schema.output import ResponseModel
from backend.utils.logger import logger

router = APIRouter(
    prefix="/superadmin/resellers",
    tags=["superadmin"],
    dependencies=[Depends(get_current_superadmin)],
)


class MemberRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    admin_id: int = Field(ge=1)


def _fail(exc: ResellerError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"success": False, "message": exc.message})


def _summary(row: dict) -> dict:
    view = reseller.public_view(row)
    view["panels"] = reseller.allowed_panels(row["admin_id"])
    view["members"] = reseller.members(row["admin_id"])
    view["stats"] = reseller.stats(row["admin_id"])
    view["login_links"] = reseller.login_links(row["slug"]) if row.get("slug") else []
    return view


@router.get("", description="Every reseller with their members")
def list_resellers():
    return ResponseModel(
        success=True, message="ok", data=[_summary(r) for r in reseller.list_resellers()]
    )


@router.post("/{reseller_id}/attach", description="Attach an existing sub-admin to a reseller")
async def attach_member(reseller_id: int, body: MemberRef, admin: dict = Depends(get_current_superadmin)):
    try:
        member = await reseller.attach(reseller_id, body.admin_id)
    except ResellerError as exc:
        return _fail(exc)
    logger.info("admin %s attached to reseller %s", body.admin_id, reseller_id)
    return ResponseModel(success=True, message="Member attached", data=member)


@router.post("/{reseller_id}/detach", description="Take a member back from a reseller")
async def detach_member(reseller_id: int, body: MemberRef):
    try:
        await reseller.detach(reseller_id, body.admin_id)
    except ResellerError as exc:
        return _fail(exc)
    logger.info("admin %s detached from reseller %s", body.admin_id, reseller_id)
    return ResponseModel(success=True, message="Member detached")


@router.post("/{reseller_id}/revoke", description="End a reseller; their members come back to you")
async def revoke_reseller(reseller_id: int):
    try:
        detached = await reseller.revoke(reseller_id)
    except ResellerError as exc:
        return _fail(exc)
    logger.info("reseller %s revoked (%d members detached)", reseller_id, len(detached))
    return ResponseModel(success=True, message="Reseller revoked", data={"detached": detached})
