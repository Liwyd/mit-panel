"""Conservative attribution of whole-node hourly counters to ingress servers."""
from collections import defaultdict
from math import isfinite

from backend.services.monitoring import store, topology


def host(key):
    parts = (key or "").split(":")
    if len(parts) >= 2 and parts[0] in ("server", "service") and parts[1].isdigit():
        return int(parts[1])


def resolve(graph, configs, changed=()):
    """Follow user-traffic edges. Never allocate a fraction based on socket count."""
    hosts = {h["server_id"]: h for h in graph["hosts"]}
    nodes = {}
    by_address = defaultdict(set)
    inactive = set()
    for n in graph["nodes"]:
        d = n["discovered"]
        if n.get("removed_at") or str(d.get("status")).lower() == "disabled":
            inactive.add(f"{n['panel_id']}:{n['node_id']}")
            continue
        key = f"{n['panel_id']}:{n['node_id']}"
        nodes[key] = n
        if d.get("address"):
            by_address[d["address"].lower()].add(key)
    ingress = {i for i,h in hosts.items() if "iran_ingress" in h["roles"]}
    gateways = defaultdict(set)
    exits = defaultdict(set)
    blocked = {}
    unowned = set()
    changed = set(changed)
    uncertain_config_groups = {
        (r.get("observed_host_key"), r.get("kind"), r.get("config_group"))
        for r in graph["routes"] if r.get("mode") == "candidate" and r.get("config_group")
    }
    # A port is not a Marzban node identity. Multiple ports on one node
    # represent just one usage counter, even on parallel gateway paths.
    for r in graph["routes"]:
        src, dst = host(r["source_key"]), host(r.get("target_key"))
        group = (r.get("observed_host_key"), r.get("kind"), r.get("config_group"))
        if r.get("passive") or r.get("mode") != "observed" or group in uncertain_config_groups:
            continue
        evidence = str(r.get("kind") or r.get("evidence") or "").lower()
        # BackPack's managed Xray dial is not Xray dokodemo forwarding. Never
        # turn it into a Marzban node exit merely because its name says xray.
        if evidence == "backpack_xray_dial":
            continue
        # Passive sockets corroborate a direction selected from independent
        # role/config evidence, but can never establish whole-node ownership.
        if r.get("passive") or evidence.startswith("passive_"):
            continue
        if r.get("service_state") == "inactive":
            continue
        reliable = (not r.get("stale") and r.get("confidence") != "low"
                    and r.get("service_state") == "active")
        if r.get("resolution_status", "").startswith("ambiguous"):
            reliable = False
        role_supported = r.get("direction_status") == "role_supported_independent"
        is_explicit_ingress_bridge = evidence in {"backpack_client", "backpack_l3_dial", "backpack_kernel_peer"}
        is_role_supported_bridge = role_supported and evidence in {
            "backpack_awg_dial", "backpack_naive_dial", "backpack_kernel_peer",
        }
        if (is_explicit_ingress_bridge or is_role_supported_bridge) and dst is not None and src in ingress:
            if src in ingress and not reliable:
                blocked[src] = "unstable_route"
            gateways[dst].add(src if reliable and src in ingress else None)
        elif (role_supported and evidence in {"backpack_awg_dial", "backpack_naive_dial", "backpack_kernel_peer"}
              and src is not None and "gateway" in hosts.get(src, {}).get("roles", [])):
            keys = by_address.get(str(r.get("remote_address") or "").lower(), set())
            if keys:
                exits[src].update(keys)
                if not reliable or len(keys) != 1:
                    unowned.update(keys)
        elif src is not None and ("xray" in evidence or "dokodemo" in evidence):
            keys = by_address.get(str(r.get("remote_address") or "").lower(), set())
            if not keys:
                continue
            exits[src].update(keys)
            if not reliable or len(keys) != 1:
                unowned.update(keys)
    owners = defaultdict(set)
    auto = defaultdict(set)
    for gateway, parents in gateways.items():
        if not exits[gateway]:
            for sid in parents - {None}:
                blocked[sid] = "incomplete_route"
    for gateway, keys in exits.items():
        parents = gateways[gateway] or ({gateway} if gateway in ingress else {None})
        for key in keys:
            owners[key].update(parents)
        for sid in parents - {None}:
            auto[sid].update(keys)
            if f"server:{gateway}" in changed or hosts.get(gateway, {}).get("stale", True):
                blocked[sid] = "unstable_route"
    manual = {}
    for cfg in configs:
        sid = cfg["server_id"]
        if cfg.get("node_coefficients"):
            manual[sid] = cfg["node_coefficients"]
            for key in manual[sid]:
                owners[key].add(sid)
    mapped, info = {}, {}
    for sid, h in hosts.items():
        explicit = manual.get(sid, {})
        keys = set(explicit) or auto[sid]
        candidate_keys = set(explicit) | set(auto[sid])
        reason = blocked.get(sid)
        mapping = {}
        info[sid] = {"roles": h["roles"], "role": next(iter(h["roles"]), "other")}
        if not keys:
            reason = "missing_agent" if not h.get("agent_present") else "incomplete_route"
        elif not explicit and (h["stale"] or f"server:{sid}" in changed):
            reason = "unstable_route"
        elif explicit and auto[sid] and set(explicit) != auto[sid]:
            reason = "incomplete_route"
        for key in keys:
            n = nodes.get(key)
            if owners[key] != {sid} or key in unowned:
                reason = "shared_node"
                break
            if key in inactive or (n is None and graph["nodes"]):
                reason = "unstable_route"
                break
            if n and (n["stale"] or n["key"] in changed or
                      str(n["discovered"].get("status")).lower() != "connected"):
                reason = "unstable_route"
                break
            coeff = n["discovered"].get("usage_coefficient") if n else explicit.get(key)
            if not isinstance(coeff, (int,float)) or not isfinite(coeff) or coeff <= 0:
                reason = "invalid_coefficient"
                break
            mapping[key] = coeff
        if not reason and mapping:
            mapped[str(sid)] = mapping
        candidate_coefficients = {}
        candidate_invalid = False
        for key in candidate_keys:
            n = nodes.get(key)
            coeff = n["discovered"].get("usage_coefficient") if n else explicit.get(key)
            if isinstance(coeff, (int, float)) and isfinite(coeff) and coeff > 0:
                candidate_coefficients[key] = coeff
            else:
                candidate_coefficients[key] = None
                candidate_invalid = True
        info[sid].update({"mapping_source": "manual" if explicit else ("auto" if keys else "none"),
                     "mapping_reason": reason or "ready",
                     # Candidate set is useful for a clearly labeled pooled
                     # usage view. It must not be used as exclusive attribution.
                     "candidate_coefficients": candidate_coefficients,
                     "candidate_invalid": candidate_invalid})
    return mapped, info


def plan(conn, servers, at, start):
    graph = topology.view(conn, [], servers, at)
    changed = {r[0] for r in conn.execute(
        "SELECT DISTINCT entity_key FROM mon_topology_changes WHERE detected_at>=?", (store.iso(start),))}
    from backend.services.monitoring.overhead import get_config
    return resolve(graph, get_config(conn), changed)
