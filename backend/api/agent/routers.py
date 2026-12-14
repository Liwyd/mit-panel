"""Endpoint the lightweight per-server agent talks to.

Deliberately outside the superadmin/admin auth scheme: the agent identifies
itself with the per-server token issued when the server was added (checked
against the DB on every call, not a shared secret), and it's the only party
that ever calls this. No listening port is needed on the monitored server -
the agent only ever makes outbound requests, which is what keeps it usable
behind NAT/firewalls without opening anything up.
"""

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from backend.db import crud
from backend.db.engin import get_db
from backend.db.model import Servers
from backend.services.monitoring import ingest

router = APIRouter(prefix="/agent", tags=["Agent"])


def _verify_agent_token(
    request: Request,
    x_agent_token: str = Header(..., alias="X-Agent-Token"),
    db: Session = Depends(get_db),
) -> Servers:
    # Agents never call through a reseller's /r/<slug>/ address.
    if getattr(request.state, "reseller_slug", None) is not None:
        raise HTTPException(status_code=401, detail="Invalid agent token")
    server = crud.get_server_by_token(db, x_agent_token)
    if not server:
        raise HTTPException(status_code=401, detail="Invalid agent token")
    return server


async def _read_body(request: Request) -> bytes:
    """The raw request body, refusing anything over the 256 KiB the contract
    allows - checked on the declared length first and again while reading, so
    a client that lies about it (or sends chunked) is stopped too."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > ingest.MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Heartbeat body too large")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > ingest.MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail="Heartbeat body too large")
    return bytes(body)


@router.post("/heartbeat", description="Agent metrics push (v1 legacy payload or v2)")
async def heartbeat(request: Request, server: Servers = Depends(_verify_agent_token)):
    server_id, server_name = server.id, server.name
    body = await _read_body(request)
    try:
        # Blocking SQLite work: off the event loop.
        return await run_in_threadpool(ingest.handle_heartbeat, server_id, server_name, body)
    except ingest.IngestError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)
