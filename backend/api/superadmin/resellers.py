"""Superadmin API for the reseller («نماینده») tier.

List the resellers with their members, attach an existing sub-admin to one,
detach it, promote, and revoke resellers. Bot token setup stays in the bot.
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


class AttachInput(MemberRef):
    confirm_transfer: bool = Field(default=False, strict=True)


class PromoteInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    admin_id: int = Field(ge=1)
    panels: list[str] = Field(min_length=1, max_length=100)


class PanelsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    panels: list[str] = Field(min_length=1, max_length=100)


def _fail(exc: ResellerError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content=exc.payload())


def _summary(row: dict) -> dict:
    rid = row["admin_id"]
    view = reseller.public_view(row)
    view["panels"] = reseller.allowed_panels(rid)
    view["members"] = reseller.members(rid)
    view["stats"] = reseller.stats(rid)
    view["login_links"] = reseller.login_links(row["slug"]) if row.get("slug") else []
    view["level"] = reseller.level_of(rid)
    above = reseller.parent_of(rid)
    view["parent_id"] = above
    parent = reseller.get(above) if above is not None else None
    view["parent_username"] = parent["username"] if parent else None
    view.update(reseller.subtree_totals(rid))
    return view


@router.get("", description="Every reseller with their members")
def list_resellers():
    return ResponseModel(
        success=True, message="ok", data=[_summary(r) for r in reseller.list_resellers()]
    )


@router.post("", description="Promote an admin to a reseller (stays under their reseller if any)")
def promote_reseller(body: PromoteInput):
    try:
        row = reseller.grant_reseller(body.admin_id, panels=body.panels, nested=True)
    except ResellerError as exc:
        return _fail(exc)
    logger.info("admin %s promoted to reseller", body.admin_id)
    return ResponseModel(success=True, message="Reseller promoted", data=_summary(row))


@router.put("/{reseller_id}/panels", description="Set the panels a reseller may create sub-admins on")
def set_reseller_panels(reseller_id: int, body: PanelsInput):
    try:
        panels = reseller.set_panels(reseller_id, body.panels)
    except ResellerError as exc:
        return _fail(exc)
    logger.info("panels of reseller %s set to %s", reseller_id, panels)
    return ResponseModel(success=True, message="Panels saved", data={"panels": panels})


@router.post("/{reseller_id}/attach-preview", description="Review quota and transfer restrictions")
def preview_member(reseller_id: int, body: MemberRef):
    try:
        plan = reseller.preview_attach(reseller_id, body.admin_id)
    except ResellerError as exc:
        return _fail(exc)
    return ResponseModel(success=True, message="Transfer preview", data=plan)


@router.post("/{reseller_id}/attach", description="Attach an existing sub-admin to a reseller")
async def attach_member(reseller_id: int, body: AttachInput):
    try:
        member = await reseller.attach(reseller_id, body.admin_id, confirm_transfer=body.confirm_transfer)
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
