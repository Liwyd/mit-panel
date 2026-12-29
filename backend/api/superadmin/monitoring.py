"""Infrastructure monitoring API (docs/monitoring.md section 4).

Superadmin only. The handlers are plain `def`s: FastAPI runs them in its
threadpool, which is where the blocking SQLite work belongs. Responses are the
contract's shapes as they are (no success/message wrapper).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy.orm import Session

from backend.auth.auth import get_current_superadmin
from backend.db import crud
from backend.db.engin import get_db
from backend.services.monitoring import admin as mon_admin
from backend.services.monitoring import alerts, commands, insights, renewals, store, views, overhead, topology
from backend.utils.logger import logger

router = APIRouter(
    prefix="/superadmin/monitoring",
    tags=["monitoring"],
    dependencies=[Depends(get_current_superadmin)],
)


class RenewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    domain: str = Field(min_length=1, max_length=253)
    force: bool = False


class CertIgnoreIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    domain: str = Field(min_length=1, max_length=253)
    reason: str | None = Field(default=None, max_length=200)


class CertRemoveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    domain: str = Field(min_length=1, max_length=253)


class NetworkOverheadConfigIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    server_id: int = Field(ge=1)
    roles: list[Literal["iran_ingress", "gateway", "node", "other"]] = Field(default_factory=list, max_length=8)
    route_ids: list[str] = Field(default_factory=list, max_length=16)
    route_mode: Literal["shared", "multi_node"] = "shared"
    cost_per_gb: float | None = Field(default=None, ge=0, le=1_000_000_000)
    cost_currency: Literal["toman", "usd", "eur"] = "toman"
    rx_weight: float = Field(default=1, ge=0, le=100)
    tx_weight: float = Field(default=0, ge=0, le=100)
    node_coefficients: dict[str, float] = Field(default_factory=dict)

    @field_validator("route_ids")
    @classmethod
    def clean_routes(cls, value):
        return list(dict.fromkeys(x.strip() for x in value if x.strip()))

    @field_validator("node_coefficients")
    @classmethod
    def clean_coefficients(cls, value):
        if len(value) > 200 or any(not 0 <= v <= 100 for v in value.values()):
            raise ValueError("node coefficients must be between 0 and 100")
        return value


class NetworkOverheadSnapshotIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["parsabr", "backpack"]
    server_id: int | None = Field(default=None, ge=1)
    quota_gb: float | None = Field(default=None, ge=0)
    package_gb: float | None = Field(default=None, ge=0)
    counter_gb: float | None = Field(default=None, ge=0)
    at: str | None = Field(default=None, max_length=40)

    @model_validator(mode="after")
    def require_reading(self):
        if self.source == "parsabr" and self.quota_gb is None and self.package_gb is None:
            raise ValueError("Parsabr snapshots need quota_gb or package_gb")
        if self.source == "backpack" and self.counter_gb is None:
            raise ValueError("BackPack snapshots need counter_gb")
        return self


class TopologyOverrideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    panel_id: int = Field(ge=1)
    node_id: int = Field(ge=1)
    name: str | None = Field(default=None, max_length=128)
    address: str | None = Field(default=None, max_length=253)
    port: int | None = Field(default=None, ge=1, le=65535)
    api_port: int | None = Field(default=None, ge=1, le=65535)
    protocol: str | None = Field(default=None, max_length=64)
    roles: list[Literal["iran_ingress", "gateway", "node", "master", "mit", "other"]] | None = Field(default=None, max_length=8)
    route_ids: list[str] | None = Field(default=None, max_length=16)
    reason: str | None = Field(default=None, max_length=200)

    @field_validator("address")
    @classmethod
    def safe_address(cls, value):
        if value is not None and (not topology.ADDRESS_RE.fullmatch(value) or "://" in value):
            raise ValueError("address must be a host or IP, without a URL or credentials")
        return value

    @field_validator("protocol")
    @classmethod
    def safe_protocol(cls, value):
        if value is not None and not topology.PROTOCOL_RE.fullmatch(value):
            raise ValueError("protocol contains invalid characters")
        return value

    @field_validator("route_ids")
    @classmethod
    def clean_route_ids(cls, values):
        if values is None:
            return None
        return list(dict.fromkeys(v.strip() for v in values if v.strip()))


class TopologyHostOverrideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    server_id: int = Field(ge=1)
    name: str | None = Field(default=None, max_length=128)
    addresses: list[str] | None = Field(default=None, max_length=16)
    roles: list[Literal["iran_ingress", "gateway", "node", "master", "mit", "other"]] | None = Field(default=None, max_length=8)
    route_ids: list[str] | None = Field(default=None, max_length=16)
    reason: str | None = Field(default=None, max_length=200)

    @field_validator("addresses")
    @classmethod
    def safe_addresses(cls, values):
        if values is not None and any(not topology.ADDRESS_RE.fullmatch(value) or "://" in value for value in values):
            raise ValueError("addresses must be host names or IPs, without URLs or credentials")
        return list(dict.fromkeys(values)) if values is not None else None

    @field_validator("route_ids")
    @classmethod
    def clean_host_route_ids(cls, values):
        if values is None:
            return None
        return list(dict.fromkeys(v.strip() for v in values if v.strip()))


class TopologyRouteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_key: str = Field(min_length=1, max_length=256)
    target_key: str | None = Field(default=None, max_length=256)
    local_port: int | None = Field(default=None, ge=1, le=65535)
    remote_address: str | None = Field(default=None, max_length=253)
    remote_port: int | None = Field(default=None, ge=1, le=65535)
    protocol: str | None = Field(default=None, max_length=64)
    reason: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def route_target(self):
        if self.target_key is None and (self.remote_address is None or self.remote_port is None):
            raise ValueError("route requires a target_key or remote_address and remote_port")
        if self.remote_address is not None and (not topology.ADDRESS_RE.fullmatch(self.remote_address) or "://" in self.remote_address):
            raise ValueError("remote_address must be a host or IP, without a URL or credentials")
        if self.protocol is not None and not topology.PROTOCOL_RE.fullmatch(self.protocol):
            raise ValueError("protocol contains invalid characters")
        return self


def _domain_or_400(domain: str) -> str:
    domain = domain.strip()
    if not commands.DOMAIN_RE.match(domain):
        raise HTTPException(status_code=400, detail="invalid domain")
    return domain


def _server_or_404(db: Session, server_id: int):
    server = crud.get_server_by_id(db, server_id)
    if server is None:
        raise HTTPException(status_code=404, detail="Server not found")
    return server


def _server_dict(s) -> dict:
    return {"id": s.id, "name": s.name, "created_at": s.created_at, "last_seen_at": s.last_seen_at,
            "cpu_cores": s.cpu_cores, "token": s.token}


class RenewalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount: Decimal | None = None
    currency: Literal["TOMAN", "USD", "EUR"] = "TOMAN"
    day: int | None = Field(default=None, ge=1, le=31, strict=True)


def _ids(raw: str | None, limit: int = views.MAX_SERIES) -> list[int]:
    ids: list[int] = []
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        if not part.isdigit():
            raise HTTPException(status_code=400, detail="server_ids must be a comma-separated list of numbers")
        if int(part) not in ids:
            ids.append(int(part))
    if len(ids) > limit:
        raise HTTPException(status_code=400, detail=f"at most {limit} servers")
    return ids


# --------------------------------------------------------------------- fleet


@router.get("/renewals", description="Upcoming configured server renewals")
def get_renewals(db: Session = Depends(get_db)):
    on = renewals.today(store.now())
    with store.connect() as conn:
        items = []
        for server in crud.get_all_servers(db):
            entry = renewals.state(conn, server.id, server.token, on)
            if entry["day"] is not None:
                items.append({"server_id": server.id, "server_name": server.name, **entry})
    return {"items": sorted(items, key=lambda item: (item["next_renewal_date"], item["server_name"]))}


@router.get("/servers/{server_id}/renewal", description="Server renewal settings")
def get_renewal(server_id: int, db: Session = Depends(get_db)):
    server = _server_or_404(db, server_id)
    with store.connect() as conn:
        return renewals.state(conn, server.id, server.token, renewals.today(store.now()))


@router.put("/servers/{server_id}/renewal", description="Set or disable a server's monthly renewal")
def put_renewal(server_id: int, body: RenewalIn, background_tasks: BackgroundTasks,
                db: Session = Depends(get_db)):
    server = _server_or_404(db, server_id)
    try:
        result = renewals.configure(server.id, server.token, server.name, body.amount, body.currency,
                                    body.day, renewals.today(store.now()))
        if body.amount is not None and body.currency != "TOMAN":
            background_tasks.add_task(renewals.warm_estimates, body.currency)
        return result
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/fleet", description="Every server with its latest numbers, status and alerts")
def get_fleet(db: Session = Depends(get_db)):
    servers = [_server_dict(s) for s in crud.get_all_servers(db)]
    with store.connect() as conn:
        return views.fleet(conn, servers, store.now())


@router.get("/servers/{server_id}", description="Everything known about one server")
def get_server(server_id: int, db: Session = Depends(get_db)):
    server = _server_dict(_server_or_404(db, server_id))
    with store.connect() as conn:
        return views.server_detail(conn, server, store.now())


@router.get("/servers/{server_id}/insights", description="Evidence-based observations over 24 h or 7 d")
def get_insights(server_id: int, window: str = Query("24h", pattern="^(24h|7d)$"),
                 db: Session = Depends(get_db)):
    _server_or_404(db, server_id)
    with store.connect() as conn:
        return insights.compute(conn, server_id, window, store.now())


# ------------------------------------------------------------------- history


@router.get("/history", description="Time series, resolution chosen from the range")
def get_history(
    server_ids: str = Query(..., min_length=1, max_length=200),
    metrics: str = Query(..., min_length=1, max_length=400),
    range_: str = Query("1h", alias="range"),
):
    ids = _ids(server_ids)
    names = list(dict.fromkeys(m.strip() for m in metrics.split(",") if m.strip()))
    if not ids or not names:
        raise HTTPException(status_code=400, detail="server_ids and metrics are required")
    if range_ not in views.RANGES:
        raise HTTPException(status_code=400, detail=f"range must be one of {', '.join(views.RANGES)}")
    unknown = [m for m in names if m not in store.METRIC_BY_NAME]
    if unknown:
        raise HTTPException(status_code=400, detail=f"unknown metric: {', '.join(unknown)}")
    if len(ids) * len(names) > views.MAX_SERIES:
        raise HTTPException(status_code=400, detail=f"at most {views.MAX_SERIES} series per request")
    with store.connect() as conn:
        return views.history(conn, ids, names, range_, store.now())


@router.get("/traffic", description="Daily rx/tx totals per server")
def get_traffic(
    range_: str = Query("7d", alias="range"),
    server_ids: str | None = Query(None, max_length=200),
    db: Session = Depends(get_db),
):
    if range_ not in views.TRAFFIC_RANGES:
        raise HTTPException(status_code=400, detail=f"range must be one of {', '.join(views.TRAFFIC_RANGES)}")
    ids = _ids(server_ids, limit=100) or [s.id for s in crud.get_all_servers(db)]
    with store.connect() as conn:
        return views.traffic(conn, ids, range_, store.now())


@router.get("/network-overhead", description="Read-only infrastructure and Marzban traffic comparison")
def get_network_overhead(hours: int = Query(24, ge=1, le=48), db: Session = Depends(get_db)):
    servers = [{"id": s.id, "name": s.name} for s in crud.get_all_servers(db)]
    with store.connect() as conn:
        return overhead.summary(conn, servers, hours, store.now())


@router.get("/network-overhead/config", description="Server route and cost settings")
def get_network_overhead_config(db: Session = Depends(get_db)):
    servers = [{"id": s.id, "name": s.name} for s in crud.get_all_servers(db)]
    with store.connect() as conn:
        configs = {x["server_id"]: x for x in overhead.get_config(conn)}
        nodes_by_key = {(r["panel_id"], r["node_id"]): dict(r) for r in conn.execute(
            "SELECT panel_id,node_id,name,status FROM mon_nodes")}
        for r in conn.execute("SELECT panel_id,node_id,MAX(name) name FROM mon_overhead_node_hourly GROUP BY panel_id,node_id"):
            nodes_by_key.setdefault((r["panel_id"], r["node_id"]),
                                    {"panel_id": r["panel_id"], "node_id": r["node_id"],
                                     "name": r["name"], "status": "unknown"})
        nodes = sorted(nodes_by_key.values(), key=lambda n: (n["panel_id"], n["node_id"]))
    return {"nodes": [{**n, "key": f"{n['panel_id']}:{n['node_id']}"} for n in nodes],
            "servers": [{"server_id": s["id"], "name": s["name"], **configs.get(s["id"], {
        "roles": [], "route_ids": [], "route_mode": "shared", "cost_per_gb": None,
        "cost_currency": "toman", "rx_weight": 1, "tx_weight": 0, "node_coefficients": {},
    })} for s in servers]}


@router.put("/network-overhead/config", description="Save server route and cost settings")
def put_network_overhead_config(data: NetworkOverheadConfigIn, db: Session = Depends(get_db)):
    _server_or_404(db, data.server_id)
    with store.connect() as conn:
        return overhead.put_config(conn, data.model_dump())


@router.post("/network-overhead/snapshots", description="Record a manual Parsabr or BackPack reading")
def post_network_overhead_snapshot(data: NetworkOverheadSnapshotIn, db: Session = Depends(get_db)):
    if data.server_id is not None:
        _server_or_404(db, data.server_id)
    if data.at and store.parse_iso(data.at) is None:
        raise HTTPException(status_code=400, detail="at must be an ISO timestamp")
    with store.connect() as conn:
        overhead.add_snapshot(conn, data.model_dump(), store.now())
    return {"ok": True}


@router.get("/network-overhead/topology", description="Evidence-backed Marzban and agent topology")
def get_network_topology(db: Session = Depends(get_db)):
    panels = [{"id": p.id, "name": p.name} for p in crud.get_all_panels(db) if p.panel_type == "marzban"]
    servers = [{"id": s.id, "name": s.name} for s in crud.get_all_servers(db)]
    with store.connect() as conn:
        return topology.view(conn, panels, servers, store.now())


@router.post("/network-overhead/topology/overrides", description="Save a manual node metadata/role override")
def put_network_topology_override(data: TopologyOverrideIn, db: Session = Depends(get_db)):
    panel = crud.get_panel_by_id(db, data.panel_id)
    if panel is None:
        raise HTTPException(status_code=404, detail="Panel not found")
    if panel.panel_type != "marzban":
        raise HTTPException(status_code=400, detail="Topology overrides require a Marzban panel")
    payload = data.model_dump(exclude_unset=True)
    reason = payload.pop("reason", None)
    panel_id, node_id = payload.pop("panel_id"), payload.pop("node_id")
    with store.connect() as conn:
        try:
            return topology.set_override(conn, panel_id, node_id, payload, reason, store.now())
        except topology.TopologyError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.delete("/network-overhead/topology/overrides/{panel_id}/{node_id}")
def delete_network_topology_override(panel_id: int, node_id: int, db: Session = Depends(get_db)):
    panel = crud.get_panel_by_id(db, panel_id)
    if panel is None:
        raise HTTPException(status_code=404, detail="Panel not found")
    with store.connect() as conn:
        try:
            return {"cleared": topology.clear_override(conn, panel_id, node_id, store.now())}
        except topology.TopologyError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.post("/network-overhead/topology/host-overrides", description="Save explicit host identity and role overrides")
def put_network_topology_host_override(data: TopologyHostOverrideIn, db: Session = Depends(get_db)):
    if crud.get_server_by_id(db, data.server_id) is None:
        raise HTTPException(status_code=404, detail="Server not found")
    payload = data.model_dump(exclude_unset=True)
    reason = payload.pop("reason", None)
    server_id = payload.pop("server_id")
    with store.connect() as conn:
        return topology.set_host_override(conn, server_id, payload, reason, store.now())


@router.delete("/network-overhead/topology/host-overrides/{server_id}")
def delete_network_topology_host_override(server_id: int, db: Session = Depends(get_db)):
    if crud.get_server_by_id(db, server_id) is None:
        raise HTTPException(status_code=404, detail="Server not found")
    with store.connect() as conn:
        return {"cleared": topology.clear_host_override(conn, server_id, store.now())}


@router.post("/network-overhead/topology/routes", description="Record a manually asserted directed route")
def post_network_topology_route(data: TopologyRouteIn):
    with store.connect() as conn:
        return topology.add_manual_route(conn, data.model_dump(), store.now())


@router.put("/network-overhead/topology/routes/{route_id}", description="Edit a manually asserted directed route")
def put_network_topology_route(route_id: str, data: TopologyRouteIn):
    with store.connect() as conn:
        try:
            return topology.update_manual_route(conn, route_id, data.model_dump(), store.now())
        except topology.TopologyError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.delete("/network-overhead/topology/routes/{route_id}")
def delete_network_topology_route(route_id: str):
    with store.connect() as conn:
        return {"deleted": topology.delete_manual_route(conn, route_id, store.now())}


@router.post("/network-overhead/topology/changes/{change_id}/ack")
def acknowledge_network_topology_change(change_id: int = Path(ge=1)):
    with store.connect() as conn:
        changed = topology.acknowledge_change(conn, change_id, store.now())
        conn.commit()
        if not changed and conn.execute("SELECT 1 FROM mon_topology_changes WHERE id=?", (change_id,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="Topology change not found")
        return {"acknowledged": True}


@router.get("/processes/{server_id}", description="Top processes aggregated over a range")
def get_processes(server_id: int, range_: str = Query("24h", alias="range"), db: Session = Depends(get_db)):
    _server_or_404(db, server_id)
    if range_ not in views.PROCESS_RANGES:
        raise HTTPException(status_code=400, detail=f"range must be one of {', '.join(views.PROCESS_RANGES)}")
    with store.connect() as conn:
        return views.processes(conn, server_id, range_, store.now())


# -------------------------------------------------------------------- events


@router.get("/events", description="Incidents, newest first")
def get_events(
    server_id: int | None = Query(None, ge=0),
    severity: str | None = Query(None, pattern="^(info|warning|critical)$"),
    kind: str | None = Query(None, max_length=64),
    status: str = Query("all", pattern="^(active|resolved|all)$"),
    from_: str | None = Query(None, alias="from", max_length=40),
    to: str | None = Query(None, max_length=40),
    limit: int = Query(200, ge=1, le=1000),
):
    start, end = store.parse_iso(from_), store.parse_iso(to)
    if (from_ and start is None) or (to and end is None):
        raise HTTPException(status_code=400, detail="from/to must be ISO timestamps")
    with store.connect() as conn:
        return {"events": views.events(
            conn, server_id=server_id, severity=severity, kind=kind, status=status,
            start=store.iso(start) if start else None, end=store.iso(end) if end else None, limit=limit,
        )}


@router.post("/events/{event_id}/ack", description="Acknowledge an incident")
def ack_event(event_id: int, admin: dict = Depends(get_current_superadmin)):
    with store.connect() as conn:
        ev = views.ack_event(conn, event_id, admin.get("username") or "superadmin", store.now())
    if ev is None:
        raise HTTPException(status_code=404, detail="Event not found")
    return ev


@router.post("/events/{event_id}/dismiss", description="Close an incident by hand and keep it closed until it clears")
def dismiss_event(event_id: int, admin: dict = Depends(get_current_superadmin)):
    with store.connect() as conn:
        ev = alerts.dismiss_event(conn, event_id, admin.get("username") or "superadmin", store.now())
        conn.commit()
    if ev is None:
        raise HTTPException(status_code=404, detail="Event not found")
    return ev


# ----------------------------------------------------------------- settings


@router.get("/settings", description="Global thresholds, notifications and retention")
def get_settings():
    return store.settings()


@router.put("/settings", description="Change global monitoring settings (partial)")
def put_settings(body: mon_admin.SettingsIn):
    return mon_admin.put_settings(body)


@router.get("/servers/{server_id}/config", description="One server's monitoring config")
def get_server_config(server_id: int, db: Session = Depends(get_db)):
    _server_or_404(db, server_id)
    with store.connect() as conn:
        return store.get_config(conn, server_id)


@router.put("/servers/{server_id}/config", description="Change one server's monitoring config (partial)")
def put_server_config(server_id: int, body: mon_admin.ConfigIn, db: Session = Depends(get_db),
                      admin: dict = Depends(get_current_superadmin)):
    _server_or_404(db, server_id)
    with store.connect() as conn:
        config = mon_admin.put_config(conn, server_id, body)
    logger.info("Monitoring config of server #%s changed by %s", server_id, admin.get("username"))
    return config


# ------------------------------------------------------------------ silences


@router.get("/silences", description="Active and upcoming silences")
def get_silences():
    with store.connect() as conn:
        return {"silences": mon_admin.list_silences(conn, store.now())}


@router.post("/silences", description="Silence notifications for a server and/or alert kind")
def post_silence(body: mon_admin.SilenceIn, db: Session = Depends(get_db),
                 admin: dict = Depends(get_current_superadmin)):
    if body.server_id is not None:
        _server_or_404(db, body.server_id)
    with store.connect() as conn:
        return mon_admin.create_silence(conn, body, admin.get("username") or "superadmin", store.now())


@router.delete("/silences/{silence_id}", description="Remove a silence")
def delete_silence(silence_id: int):
    with store.connect() as conn:
        if not mon_admin.delete_silence(conn, silence_id):
            raise HTTPException(status_code=404, detail="Silence not found")
    return {"deleted": silence_id}


# ----------------------------------------------------------- certs, commands


@router.get("/certs", description="Every certificate on every server, with days left")
def get_certs(db: Session = Depends(get_db)):
    names = {s.id: s.name for s in crud.get_all_servers(db)}
    with store.connect() as conn:
        return {"certs": views.certs(conn, names, store.now())}


@router.post("/servers/{server_id}/certs/renew", description="Ask the agent to renew a certificate")
def renew_cert(server_id: int, body: RenewIn, db: Session = Depends(get_db),
               admin: dict = Depends(get_current_superadmin)):
    _server_or_404(db, server_id)
    who = admin.get("username") or "superadmin"
    with store.connect() as conn:
        try:
            command_id = commands.request_cert_renew(conn, server_id, body.domain, body.force, who, store.now())
        except commands.CommandError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)
    logger.info("Certificate renewal of %s requested on server #%s by %s (command %s)",
                body.domain, server_id, who, command_id)
    return {"id": command_id, "status": "pending"}


@router.post("/servers/{server_id}/certs/remove",
             description="Ask the agent to stop acme.sh renewing a certificate (files stay; the panel then ignores it)")
def remove_cert(server_id: int, body: CertRemoveIn, db: Session = Depends(get_db),
                admin: dict = Depends(get_current_superadmin)):
    _server_or_404(db, server_id)
    who = admin.get("username") or "superadmin"
    with store.connect() as conn:
        try:
            command_id = commands.request_cert_remove(conn, server_id, body.domain, who, store.now())
        except commands.CommandError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)
    logger.info("Removing %s from acme.sh auto-renewal requested on server #%s by %s (command %s)",
                body.domain, server_id, who, command_id)
    return {"id": command_id, "status": "pending"}


@router.post("/servers/{server_id}/certs/ignore",
             description="Stop alerting on a certificate (panel-side only; reversible)")
def ignore_cert(server_id: int, body: CertIgnoreIn, db: Session = Depends(get_db),
                admin: dict = Depends(get_current_superadmin)):
    server = _server_or_404(db, server_id)
    domain = _domain_or_400(body.domain)
    who = admin.get("username") or "superadmin"
    with store.connect() as conn:
        row = mon_admin.ignore_cert(conn, server_id, server.name, domain, body.reason, who, store.now())
    logger.info("Certificate %s on server #%s ignored by %s", domain, server_id, who)
    return row


@router.delete("/servers/{server_id}/certs/ignore", description="Watch an ignored certificate again")
def unignore_cert(server_id: int, domain: str = Query(..., min_length=1, max_length=253),
                  db: Session = Depends(get_db), admin: dict = Depends(get_current_superadmin)):
    _server_or_404(db, server_id)
    domain = _domain_or_400(domain)
    with store.connect() as conn:
        removed = mon_admin.unignore_cert(conn, server_id, domain)
    logger.info("Certificate %s on server #%s un-ignored by %s", domain, server_id, admin.get("username"))
    return {"server_id": server_id, "domain": domain, "ignored": False, "removed": removed}


@router.get("/commands", description="Audit log of reboot and certificate commands")
def get_commands(server_id: int | None = Query(None, ge=1), limit: int = Query(100, ge=1, le=500)):
    with store.connect() as conn:
        return {"commands": views.command_log(conn, server_id, limit)}


@router.get("/storage", description="Row counts and sizes of the monitoring tables")
def get_storage():
    with store.connect() as conn:
        return views.storage(conn)
