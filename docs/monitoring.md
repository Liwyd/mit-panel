# Infrastructure Monitoring — contract

This is the single source of truth shared by the Go agent (`agent/`), the backend
(`backend/`) and the frontend (`frontend/src/pages/MonitoringPage.tsx` +
`frontend/src/pages/monitoring/*`). Change it first if the contract must change.

Principles: observational only (no automatic restarts/reboots); missing ≠ zero;
stale ≠ live; bounded everything (payload, retention, retries, process lists);
no secrets, env vars, command lines or config contents ever leave a host.

## 1. Agent → panel

`POST {PANEL_URL}/agent/heartbeat`, header `X-Agent-Token`, JSON, body ≤ 256 KiB
(backend rejects larger with 413). The browser-like User-Agent stays (WAF).

### 1.1 Legacy v1 payload (old agents, still accepted)

```json
{"cpu_percent":12.5,"cpu_cores":2,"ram_used":1,"ram_total":2,"swap_used":0,
 "swap_total":0,"disk_used":1,"disk_total":2}
```
Response: `{"reboot": bool}`. A v1 heartbeat is stored as a sample with only these
fields (everything else NULL = unknown).

### 1.2 v2 payload

Every heartbeat (default every 10 s) carries `fast`; slower sections are included
only on the beats where the agent refreshed them (absent = "not refreshed this
beat", never "zero").

```jsonc
{
  "v": 2,
  "agent": {"version": "2.1.0", "boot_id": "<uuid from /proc/sys/kernel/random/boot_id>",
            "uptime_s": 12345, "seq": 991,          // seq: monotonic per agent process
            "capabilities": ["psi","docker","systemd","certs","cert_renew","cert_remove","reboot"]},
  "ts": "2026-12-12T08:00:00Z",                     // agent clock, UTC
  "interval_s": 10,
  "fast": {
    "cpu": {"pct": 23.1, "user": 15.0, "system": 5.0, "iowait": 1.2, "steal": 0.4,
            "softirq": 1.0, "idle": 76.9, "cores": 2},
    "load": [0.42, 0.51, 0.60],
    "psi": {"cpu": {"some10": 3.1, "some60": 2.0, "some300": 1.5},
            "mem": {"some10": 0, "some60": 0, "some300": 0, "full10": 0, "full60": 0, "full300": 0},
            "io":  {"some10": 0, "some60": 0, "some300": 0, "full10": 0, "full60": 0, "full300": 0}},
    "procs": {"running": 2, "blocked": 0, "total": 180},
    "mem": {"total": 0, "available": 0, "used": 0, "buffers": 0, "cached": 0,
            "swap_total": 0, "swap_used": 0},
    "vm": {"pswpin": 0, "pswpout": 0, "oom_kill": 3},           // raw cumulative counters
    "net": {"ifaces": [{"name": "eth0", "rx_bytes": 0, "tx_bytes": 0, "rx_packets": 0,
                        "tx_packets": 0, "rx_errs": 0, "tx_errs": 0, "rx_drop": 0, "tx_drop": 0,
                        "up": true, "speed_mbps": 1000, "mtu": 1500}],
            "tcp": {"retrans_segs": 0, "out_segs": 0, "in_segs": 0, "attempt_fails": 0,
                    "estab_resets": 0, "listen_overflows": 0, "listen_drops": 0, "timeouts": 0,
                    "curr_estab": 0, "time_wait": 0},
            "conntrack": {"count": 0, "max": 0},
            "softnet": {"dropped": 0, "time_squeeze": 0}},
    "disk": {"mounts": [{"path": "/", "fs": "ext4", "total": 0, "used": 0, "avail": 0,
                         "inodes_total": 0, "inodes_used": 0}],
             "io": {"read_bytes": 0, "write_bytes": 0, "reads": 0, "writes": 0, "io_ms": 0}}
  },
  "top": {                                      // every 60 s (configurable)
    "processes": [{"pid": 1, "name": "xray", "cpu_pct": 12.0, "rss": 0, "uptime_s": 0,
                   "container": "marzban-node"}]   // ≤ 15 by CPU ∪ ≤ 15 by RSS, NO cmdline
  },
  "docker": {                                   // every 60 s, only if /var/run/docker.sock
    "available": true,
    "containers": [{"id": "abc123def456", "name": "marzban-node", "image": "gozargah/marzban-node",
                    "state": "running", "status": "Up 3 days", "restart_count": 0,
                    "oom_killed": false, "health": "healthy|unhealthy|starting|none",
                    "started_at": "...", "cpu_pct": 3.2, "mem": 0, "log_bytes": 0}],
    "images": 4, "volumes": 2
  },
  "services": [                                  // every 60 s, only the watchlist
    {"name": "nginx.service", "load": "loaded|not-found", "active": "active", "sub": "running",
     "restarts": 0, "since": "2026-12-10T10:00:00Z"}
  ],
  "checks": [                                    // every 60 s, configured TCP/HTTP local checks
    {"id": "xray-443", "ok": true, "ms": 3, "error": null}
  ],
  "static": {                                    // on start and every 6 h
    "hostname": "...", "kernel": "...", "os": "Ubuntu 22.04", "arch": "amd64",
    "cpu_model": "...", "virt": "kvm", "tcp_cc": "bbr", "qdisc": "fq",
    "ipv4": true, "ipv6": false, "ifaces_default": "eth0"
  },
  "certs": [                                     // on start, every 6 h and after a renew
    {"domain": "panel.example.com", "sans": ["panel.example.com"], "source": "acme.sh|certbot|file",
     "path": "/root/.acme.sh/panel.example.com_ecc/fullchain.cer", "ecc": true,
     "not_before": "...", "not_after": "...", "issuer": "Let's Encrypt",
     "renewable": true, "auto_renew": true}
  ],                                             // acme.sh: renewable/auto_renew are false when the
                                                 // domain dir has no <domain>.conf with Le_Domain
                                                 // (what `acme.sh --remove` leaves behind)
  "results": [                                   // results of commands since the last beat
    {"id": 17, "status": "ok|failed|rejected", "started_at": "...", "finished_at": "...",
     "exit_code": 0, "output": "last ≤ 8 KiB, secrets redacted", "error": null}
  ]
}
```

### 1.3 Response

```json
{"reboot": false,
 "config": {"version": 4, "interval_s": 10, "top_interval_s": 60, "docker_interval_s": 60,
            "services": ["nginx.service", "docker.service"],
            "checks": [{"id": "xray-443", "type": "tcp", "target": "127.0.0.1:443", "timeout_ms": 2000},
                       {"id": "panel", "type": "http", "target": "http://127.0.0.1:8000/", "timeout_ms": 3000}],
            "cert_paths": ["/etc/ssl/custom/fullchain.pem"]},
 "commands": [{"id": 17, "type": "cert_renew", "args": {"domain": "panel.example.com", "force": false}}]}
```
`reboot` is kept for v1 agents. v2 agents use `commands` (type `reboot`,
`cert_renew` or `cert_remove`). The agent sends `config_version` back implicitly by echoing nothing;
the backend always returns the current config (small).

Commands are delivered until the agent reports a result for that id (at-least-once);
the agent keeps the ids it has executed in memory and never runs an id twice.
Commands expire 15 min after creation if never picked up.

### 1.4 Allowed commands (whitelist — nothing else, ever)

- `reboot` — `systemctl reboot` (fallback `reboot`). Result is reported before rebooting.
- `cert_renew {domain, force}` — only for a domain present in the agent's latest cert
  scan with `renewable: true`. One renew at a time; 300 s hard timeout.
  - acme.sh: `<home>/acme.sh --renew -d <domain> [--ecc] --home <home> [--force]`.
    acme.sh runs its configured pre/post/reload hooks itself.
  - certbot: `certbot renew --cert-name <domain> --non-interactive [--force-renewal]`.
  - `file` source: not renewable (report `rejected`).
  - Afterwards: re-scan certs and include them in the next beat; result `ok` only if
    exit code 0 AND the new not_after is later than the old one (or acme.sh reported
    "Skipped, not due" without force → status `ok`, error "not due yet").
  - Output: last 8 KiB, with anything that looks like a key/token redacted.
  - Domain argument validated against `^[A-Za-z0-9*.-]{1,253}$` and passed as an argv
    element (never through a shell).
- `cert_remove {domain}` (capability `cert_remove`, agent >= 2.1.0) — stops acme.sh renewing a
  domain. Only for a domain in the agent's latest scan with source `acme.sh`, the acme.sh
  script present and its `<domain>.conf` still active; anything else is `rejected` with a
  reason: unknown domain; `certbot` ("certbot certificates are not removed by the agent
  (certbot delete would delete files nginx may use)"); `file`; script missing; already
  removed. Shares the renew mutex (one acme.sh job at a time), 60 s hard timeout.
  - `<home>/acme.sh --remove -d <domain> [--ecc] --home <home>`, same environment, argv-only
    exec, output capture and redaction as `cert_renew`. `acme.sh --remove` only renames
    `<domain>.conf` to `<domain>.conf.removed`; the agent never deletes any file, and the
    certificate and key files stay where they are.
  - Result `ok` on exit 0, `failed` otherwise (error `remove exited with code N`, timeout, or
    could not start). Afterwards: re-scan certs; the domain is still listed but with
    `renewable: false, auto_renew: false` (a domain dir without `<domain>.conf`, or whose
    conf has no `Le_Domain`, is always reported that way; nothing from the conf is sent).

## 2. Panel storage (SQLite, `backend/bot/db.py` → `init_db()`)

`PRAGMA journal_mode=WAL` is set once at startup (persistent). All times UTC ISO.

- `mon_samples(server_id, ts, cpu, cpu_user, cpu_sys, cpu_iowait, cpu_steal, load1, load5, load15,
   psi_cpu10, psi_mem10, psi_memfull10, psi_io10, mem_total, mem_avail, swap_total, swap_used,
   swapin_ps, swapout_ps, oom_kills, disk_total, disk_used, disk_avail, inode_pct,
   disk_read_bps, disk_write_bps, net_rx_bps, net_tx_bps, net_rx_bytes, net_tx_bytes,
   tcp_retrans_pct, tcp_estab, tcp_timewait, conntrack_pct, net_errs, net_drops,
   procs_running, procs_blocked)` — PK (server_id, ts). Rates are computed on ingest from
   counter deltas against the previous beat of the same `boot_id`; a counter decrease,
   a new boot_id or a gap > 5× interval yields NULL rates (never a spike). Byte counters
   (`net_*_bytes`) are interval deltas, so sums over a period are traffic totals.
   Raw retention 48 h.
- `mon_rollup(server_id, res, ts, metric, avg, min, max, n)` with res ∈ {60, 300, 3600};
  PK (server_id, res, ts, metric). Retention 7 d / 30 d / 90 d. Sum-type metrics
  (traffic bytes) store the sum in `avg` column renamed semantics documented in code
  (`kind` table in code). Peaks preserved via `max`.
- `mon_state(server_id PK, boot_id, seq, last_ts, agent_version, capabilities, static_json,
   docker_json, services_json, checks_json, top_json, prev_counters_json, updated_at)` —
  latest non-time-series snapshots (one row per server).
- `mon_proc_samples(server_id, ts, name, cpu_pct, rss)` — top processes, 7 d retention.
- `mon_events(id, server_id, kind, key, severity, title, detail_json, started_at, updated_at,
   resolved_at, acked_at, acked_by, notified_at)` — one row per incident; a condition
   that stays active updates `updated_at` only (dedup by (server_id, kind, key, resolved_at IS NULL)).
   Retention 180 d.
- `mon_certs(server_id, domain, source, path, not_after, not_before, issuer, sans_json,
   renewable, auto_renew, seen_at)` — PK (server_id, domain, path).
- `mon_cert_ignores(server_id, domain, ignored_by, ignored_at, reason)` — PK (server_id, domain).
   Certificates the superadmin stopped watching. A table of its own so the rescans that
   upsert and delete `mon_certs` rows never clear it; kept until restored or the server is
   deleted (no retention). `ignored_by` is the username, or `auto: removed from acme.sh` (reason
   `removed from auto-renewal`) when a `cert_remove` succeeded.
- `mon_commands(id, server_id, type, args_json, requested_by, requested_at, delivered_at,
   finished_at, status pending|delivered|ok|failed|rejected|expired, exit_code, output, error)`
   — the audit log for reboot, cert renew and cert remove. Kept 180 d.
- `mon_config(server_id PK, role, location, services_json, checks_json, cert_paths_json,
   ifaces_json, overrides_json, version)`.
- `mon_silences(id, server_id NULL=all, kind NULL=all, starts_at, ends_at, reason, created_by)`.
- `mon_nodes(node_id, panel_id, name, status, message, server_id, changed_at)` + node
  transitions recorded as `mon_events` kind `node_down`.

Storage estimate (5 servers, 10 s): raw ≈ 5×8 640×2 days ≈ 86 k rows (~25 MB max);
rollups ≈ 30 metrics × (7 d×1 440 + 30 d×288 + 90 d×24)×5 ≈ 3 M rows worst case —
to keep this down rollups store only the ~20 charted metrics. Retention runs every
10 min deleting ≤ 5 000 rows per statement.

## 3. Alert rules (defaults in `settings_store.DEFAULTS["monitoring"]`, per-server overrides in `mon_config.overrides_json`)

| kind | trigger | recovery |
|---|---|---|
| `agent_offline` | warning: no beat for 3× the effective interval (see below); critical: none for 10 min. Not raised per server when most of the fleet goes silent at once (`panel_gap`) | next beat |
| `cpu_high` | warning: cpu ≥ 80 % for 15 min; critical: ≥ 90 % for 10 min (based on ≥ 80 % of samples in the window, gaps not counted as idle). Telegram: critical only | < 75 % for 10 min |
| `cpu_pressure` | warning: PSI cpu some60 ≥ 60 for 30 min; critical ≥ 85 for 30 min. PSI is the share of time tasks waited for a CPU, not utilisation: a busy but healthy VPS sits at 40-70 % all day. Telegram: critical only | < 45 for 15 min |
| `mem_low` | warning: available < 10 % (or < 150 MB) for 5 min; critical < 5 % (or < 75 MB) | > 15 % for 10 min |
| `mem_pressure` | warning: PSI mem some60 ≥ 10 for 5 min; critical full60 ≥ 5 | below for 10 min |
| `swap_thrash` | warning: swapin+swapout ≥ 200 pages/s for 5 min together with mem pressure | below for 10 min |
| `no_swap` | info: swap_total == 0 and mem_total < 4 GB | swap appears |
| `oom_kill` | critical: oom_kill counter increases (instant event, auto-resolves after 30 min) | — |
| `disk_full` | warning ≥ 80 %, critical ≥ 90 % or avail < 2 GB; inode ≥ 90 % warning | < 75 % |
| `disk_growth` | warning: linear fit over ≥ 24 h predicts full within 7 days | prediction > 14 d |
| `net_errors` | warning: errs+drops rate > 10/s for 10 min | below for 10 min |
| `tcp_retrans` | warning: retrans % ≥ 5 % and ≥ 3× its 24 h median for 10 min | below for 10 min |
| `conntrack` | warning ≥ 80 %, critical ≥ 95 % | < 70 % |
| `container_down` | warning: watched/previously-running container exited unexpectedly | running again |
| `container_restart` | warning: restart_count +3 within 15 min | stable 30 min |
| `container_oom` | critical: oom_killed true | — |
| `service_failed` | critical: watched service active=failed or inactive while it was active | active |
| `check_failed` | warning: configured check fails 3 times in a row | 2 successes |
| `node_down` | critical: Marzban node not connected (and not disabled) for 3 min | connected |
| `cert_expiry` | warning: < 14 days; critical: < 5 days or expired. Ignored certificates (`mon_cert_ignores`) are skipped, and an open incident for one closes silently (no recovery message) | renewed |
| `reboot_detected` | info: boot_id changed | — |
| `agent_version` | info: version changed | — |
| `panel_gap` | warning: at least 3 servers **and** at least 60 % of the servers that have ever reported went silent in the same window (their last beats within 2 minutes of each other). One incident (`server_id` 0, listed among the alerts without a server) replaces the per-server `agent_offline` incidents, so at most one Telegram message goes out | the silent servers report again (closed without a message) |

Silences suppress notifications (events are still recorded). Telegram delivery via
the existing bot to `BOT_SUPERADMIN_IDS`, only for warning+critical (configurable),
at most one message per (server, kind) per 30 min, plus a recovery message.

**Telegram level per rule (`rules.<kind>.notify`).** Every rule carries `notify`:

| value | page | Telegram |
|---|---|---|
| `all` (default) | incident recorded | every announcement and the recovery |
| `critical` | incident recorded | only when the incident is critical, and its recovery only if a critical message was sent (a warning that clears without ever being critical says nothing) |
| `none` | incident recorded and shown | nothing |

It applies on top of the global `notify.severities` / `notify.enabled` and silences
(the narrowest of them wins). `cpu_high` and `cpu_pressure` default to `critical`; every
other rule to `all`. A per-server override (`overrides.<kind>.notify`) replaces the global
level for that server only. Any other value is a 422 (`PUT /settings`, `PUT /servers/{id}/config`).
`merge_monitoring` fills `notify` for saved settings that predate it, key by key: saved
values (including thresholds) are never overwritten, and an invalid saved level falls back
to the default. Saved settings are not migrated: a deployment that stored the old
`cpu_pressure` thresholds keeps them until they are edited.

**Effective interval.** "Late" and `agent_offline` are judged against the largest of: the
interval the agent last reported (`mon_state.interval_s`), the interval configured now
(`interval_s` in the settings) and a per-server `overrides.interval_s` if present. Raising
the interval therefore never flips running agents to stale/offline before they have picked
the new value up (they do so on their next beat). It is applied by `/fleet`, `/servers/{id}`
and the alert engine alike (`store.effective_interval`).

**Look-back.** Rules are evaluated over the samples of the last `max(16, longest window + 1)`
minutes (capped at 180) of the rule set in effect for that server, so a window longer than
the old fixed 16 minutes (the 30-minute `cpu_pressure`) can actually be satisfied.

## 4. API (all `GET`/`PUT`/`POST` under `/superadmin/monitoring`, superadmin only)

- `GET /fleet` → `{generated_at, summary:{total, online, offline, warning, critical, no_data,
   alerts, oom_24h, unhealthy_services, certs_expiring}, servers:[{id, name, role, location,
   status: online|stale|offline|connecting, last_seen_at, agent_version, severity,
   latest:{cpu, cores, mem_used_pct, mem_avail, swap_used, disk_pct, net_rx_bps, net_tx_bps,
   psi_cpu10, load1}|null, alerts:[{kind, severity, title}], services_bad, certs_min_days}]}`
  — `certs_expiring` and `certs_min_days` leave out ignored certificates.
- `GET /servers/{id}` → server detail: latest sample, static info, state snapshots
  (docker, services, checks, top processes), certs, config, active events.
- `GET /history?server_ids=1,2&metrics=cpu,mem_avail&range=1h|6h|24h|7d|30d|90d`
  → `{res, from, to, series:[{server_id, metric, points:[[ts, avg, min, max]]}]}`. Picks
  res automatically (raw ≤ 6 h, 60 s for 24 h, 300 s for 7 d, 3600 s beyond); ≤ 2 000
  points per series; ≤ 8 series.
- `GET /traffic?range=24h|7d|30d&server_ids=` → daily rx/tx totals per server.
- `GET /processes/{id}?range=24h` → top processes aggregated (avg/max cpu, max rss).
- `GET /events?server_id=&severity=&kind=&status=active|resolved|all&from=&to=&limit=200`
- `POST /events/{id}/ack`
- `GET/PUT /settings` — global thresholds (each rule incl. its `notify` level), notification toggles, retention.
- `GET/PUT /servers/{id}/config` — role, location, services watchlist, checks,
  cert_paths, interface selection, overrides.
- `GET/POST/DELETE /silences`
- `GET /certs` — every cert on every server + days left. Each carries `ignored: bool`,
  `ignored_at`, `ignored_by` and `ignored_reason` (null when not ignored); so do the `certs`
  of `GET /servers/{id}`.
- `POST /servers/{id}/certs/renew {domain, force}` → creates a `cert_renew` command;
  409 if a `cert_renew` or `cert_remove` is already pending for that server; 400 if the
  domain isn't in the latest scan or isn't renewable.
- `POST /servers/{id}/certs/remove {domain}` → creates a `cert_remove` command. 400 if the
  domain isn't in the latest scan, or none of its certificates comes from acme.sh, or the
  agent's capabilities lack `cert_remove` ("the agent on this server must be upgraded first
  (install.sh --upgrade)"); 409 if a `cert_renew`/`cert_remove` is pending (one shared
  check). When the result arrives with status `ok`, a `mon_cert_ignores` row is added
  (`ignored_by` `auto: removed from acme.sh`; an entry a person made earlier is kept).
- `POST /servers/{id}/certs/ignore {domain, reason?}` → ignore a certificate (panel-side,
  instant, reversible); returns the `mon_cert_ignores` row. 404 for an unknown server, 400 if
  the domain fails the domain pattern, 422 for an empty/overlong domain or a reason over
  200 chars. The domain need not be in the latest scan. An open `cert_expiry` incident for it
  is closed silently at once; fleet figures and the alert rule skip it from then on.
- `DELETE /servers/{id}/certs/ignore?domain=` → watch it again (`{server_id, domain,
  ignored: false, removed}`); the normal rule applies from its next evaluation (<= 30 s).
- `GET /commands?server_id=` — audit log (reboot, cert_renew, cert_remove) with status/output.
- `GET /storage` — row counts and approximate bytes per monitoring table, retention.
- Existing `/superadmin/servers` CRUD + reboot stay (reboot now also writes a
  `mon_commands` row; v2 agents get it via `commands`).

## 5. Frontend

`/monitoring` (superadmin), sidebar «مانیتورینگ زیرساخت». Persian RTL UI matching the
profit/customers pages. Sections: fleet summary → server cards → comparison table →
events. Server detail with tabs: نمای کلی، CPU، حافظه، دیسک، شبکه، پردازه‌ها،
Docker و سرویس‌ها، گواهی‌ها، رویدادها، اطلاعات سیستم، تنظیمات. Time ranges: live
(polls fleet every 10 s while visible), 1h, 6h, 24h, 7d, 30d, 90d. Charts are
hand-written SVG (line/area with min–max band, threshold lines, gaps for missing data,
event markers). The old Servers card and its polling leave `DashboardPage`; server
management (add/rename/delete/reorder/install snippet/reboot) moves into the new page.

The page header's «تنظیمات هشدارها» button (icon + text) opens the global settings dialog:
thresholds, the Telegram level of every rule (همه پیام‌ها / فقط بحرانی / بدون پیام (فقط در پنل)),
silences and storage. Each server's «تنظیمات» tab starts with a shortcut to that server's
overrides, where every field shows the value in effect (the server's own or the global one)
beside it.
