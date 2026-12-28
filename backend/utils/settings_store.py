"""File-based panel settings stored in the persisted data volume.

Keeps runtime-configurable options (login branding + Telegram backup) in a
small JSON file next to the database, so no DB migration is required.
"""

import os
import copy
import json
import threading
import time
from datetime import datetime, timedelta, timezone

TEHRAN = timezone(timedelta(hours=3, minutes=30))

DATA_DIR = os.environ.get("MITPANEL_DATA_DIR", "/app/data")
SETTINGS_PATH = os.path.join(DATA_DIR, "settings.json")
LOGO_PATH = os.path.join(DATA_DIR, "logo")

_lock = threading.Lock()

# In-memory cache to avoid reading settings.json from disk on every call.
_settings_cache: dict | None = None
_settings_cache_time: float = 0
_SETTINGS_CACHE_TTL = 10  # seconds


# What reaches Telegram for one alert rule: every message, only the critical
# ones (and the recovery of a critical one), or nothing at all. The incidents
# are recorded and shown on the page whatever the level is.
NOTIFY_LEVELS = ("all", "critical", "none")

# Infrastructure monitoring (docs/monitoring.md): what the agents are told to
# do, when an alert fires and where it is announced. Saved settings may hold
# only part of this dict (an older save, a single changed rule), so it is
# always read through get_monitoring_settings(), which fills in the rest.
# Per-server overrides live in the database (mon_config.overrides_json) and
# are merged over `rules` the same way.
MONITORING_DEFAULTS = {
    # Sent to every agent; any change bumps `rev`, which is part of the config
    # version the agents see.
    "interval_s": 10,
    "top_interval_s": 60,
    "docker_interval_s": 60,
    "rev": 0,
    "notify": {
        "enabled": True,
        "channel_id": -1005817026134,
        # Only these severities reach Telegram (events are recorded either way).
        "severities": ["warning", "critical"],
        # At most one message per (server, kind) in this many minutes.
        "cooldown_min": 30,
        "recovery": True,
    },
    # Retention of each table; the rollups keep the history the raw samples
    # no longer do.
    "retention": {
        "raw_hours": 48,
        "m1_days": 7,
        "m5_days": 30,
        "h1_days": 90,
        "procs_days": 7,
        "events_days": 180,
        "commands_days": 180,
        "verify_rollups_before_pruning": False,
    },
    # Alert rules (docs/monitoring.md section 3). *_min are minutes.
    "rules": {
        "agent_offline": {"enabled": True, "warn_beats": 3, "crit_min": 10, "notify": "all"},
        "cpu_high": {
            "enabled": True, "warn_pct": 80, "warn_min": 15,
            "crit_pct": 90, "crit_min": 10, "recover_pct": 75, "recover_min": 10,
            "notify": "critical",
        },
        # Pressure (PSI some60) is not utilisation: a busy but healthy VPS sits
        # at 40-70 % all day, so the defaults only flag a sustained stall.
        "cpu_pressure": {
            "enabled": True, "warn_pct": 60, "warn_min": 30,
            "crit_pct": 85, "crit_min": 30, "recover_pct": 45, "recover_min": 15,
            "notify": "critical",
        },
        "mem_low": {
            "enabled": True, "warn_pct": 10, "warn_mb": 150, "warn_min": 5,
            "crit_pct": 5, "crit_mb": 75, "crit_min": 5,
            "recover_pct": 15, "recover_min": 10, "notify": "all",
        },
        "mem_pressure": {
            "enabled": True, "warn_some60": 10, "warn_min": 5,
            "crit_full60": 5, "crit_min": 5, "recover_min": 10, "notify": "all",
        },
        "swap_thrash": {"enabled": True, "warn_pps": 200, "warn_min": 5, "recover_min": 10, "notify": "all"},
        "no_swap": {"enabled": True, "mem_gb": 4, "notify": "all"},
        "oom_kill": {"enabled": True, "resolve_min": 30, "notify": "all"},
        "disk_full": {
            "enabled": True, "warn_pct": 80, "crit_pct": 90, "crit_avail_gb": 2,
            "inode_pct": 90, "recover_pct": 75, "warn_min": 2, "recover_min": 5, "notify": "all",
        },
        "disk_growth": {
            "enabled": True, "warn_days": 7, "recover_days": 14, "min_hours": 24, "notify": "all",
        },
        "net_errors": {"enabled": True, "warn_per_s": 10, "warn_min": 10, "recover_min": 10, "notify": "all"},
        "tcp_retrans": {
            "enabled": True, "warn_pct": 5, "median_x": 3, "warn_min": 10, "recover_min": 10,
            "notify": "all",
        },
        "conntrack": {
            "enabled": True, "warn_pct": 80, "crit_pct": 95, "recover_pct": 70,
            "warn_min": 2, "recover_min": 5, "notify": "all",
        },
        "container_down": {"enabled": True, "notify": "all"},
        "container_restart": {
            "enabled": True, "count": 3, "window_min": 15, "stable_min": 30, "notify": "all",
        },
        "container_oom": {"enabled": True, "resolve_min": 60, "notify": "all"},
        "service_failed": {"enabled": True, "notify": "all"},
        "check_failed": {"enabled": True, "fails": 3, "recover_oks": 2, "notify": "all"},
        "node_down": {"enabled": True, "down_min": 3, "notify": "all"},
        "cert_expiry": {"enabled": True, "warn_days": 14, "crit_days": 5, "notify": "all"},
        "reboot_detected": {"enabled": True, "notify": "all"},
        "agent_version": {"enabled": True, "notify": "all"},
    },
}

DEFAULTS = {
    "christmas_enabled": False,
    "bot_maintenance_eur": "1.00",
    "login_title": "MIT Panel",
    "telegram_bot_token": "",
    "telegram_chat_id": "",
    "backup_enabled": False,
    "backup_interval_hours": 6,
    "bot_enabled": False,
    "bot_token": "",
    "bot_superadmin_ids": "",
    "bot_media_dir": "data/bot_media",
    "bot_min_gb": 200.0,
    "bot_max_gb": 10000.0,
    # Copy overrides for the built-in top-up bot.  They are applied directly to
    # backend.bot.texts at startup and after a dashboard save; keeping them in
    # the panel settings store avoids a second, disconnected configuration file.
    "topup_text_overrides": {},
    # The Mit panel the reseller bots call over its API. This has to be an
    # address the bot *servers* can reach directly: wunli.draking.ir sits
    # behind a tunnel meant for end users in Iran, and the tunnel drops the
    # bot's TLS handshakes, so config creation fails with a context deadline.
    # dwunli.draking.ir points straight at the main server instead.
    "bot_panel_link_url": "https://dwunli.draking.ir:4000/panpan/",
    # Tehran hour the nightly digest goes out (0-23).
    "bot_panel_login_vpn_url": "https://dwunli.draking.ir:4000/panpan/",
    "bot_panel_login_direct_url": "https://wunli.draking.ir:4000/panpan/",
    "bot_digest_hour": 22,
    # Where monitoring agents send their heartbeats, used in the install
    # command. Empty means "whichever domain the panel is open on", which is
    # wrong when one of the panel's domains is routable from the monitored
    # servers and another isn't.
    "agent_base_url": "",
    # The mit-seller server the panel installs new bots on. It is localhost
    # when mit-seller runs on this same server; otherwise its address.
    "mitseller_server": "localhost",
    # The bearer token of that server's provisioning API
    # (install.sh provisioner-setup prints both of these).
    "mitseller_provision_token": "",
    # The self-signed certificate that server presents. The panel trusts this
    # one certificate and nothing else — it is what makes a bare address safe.
    "mitseller_server_cert": "",
    # The address every bot's TLS certificate is issued to. One address for
    # every bot on purpose: it is what the certificate reminder and the
    # renewal notices are sent to, wherever the panel runs.
    "mitseller_cert_email": "mitgetcert@gmail.com",
    # Names admins see for Marzban nodes on their Analytics page, in place of
    # the names set in Marzban: {panel id: {node key: name}}, where the node
    # key is Marzban's node id, or "master" for the main server.
    "node_names": {},
    # Temporary Black Friday theme: dark login page, dark panel and a
    # countdown on the dashboard. It switches itself off once ends_at passes,
    # so nobody has to remember to turn it off. ends_at is ISO 8601 with an
    # offset.
    "black_friday_enabled": False,
    "black_friday_ends_at": "2026-11-29T23:59:59+03:30",
    # What one GB of traffic costs the business, in toman. The profit report
    # subtracts it from the revenue of every GB sold or given away.
    "cost_per_gb": 1000,
    # Gregorian dates in Tehran time. Before the first entry, cost_per_gb
    # remains the historical baseline.
    "cost_per_gb_history": [],
    # Traffic multiplier on the panels: when it is 1.4, 1 MB a user really
    # uses takes 1.4 MB of their credit. One GB of credit sold therefore costs
    # only 1 / 1.4 GB of real traffic, so the profit report divides cost_per_gb
    # by it. 1 means no multiplier.
    "traffic_multiplier": 1,
    # Fixed costs of running the business per month (servers, infrastructure,
    # staff), in toman. The profit page subtracts it from gross profit to get
    # net profit.
    "fixed_monthly_cost": 0,
    # Monthly manual costs before the first change retain the legacy value.
    "fixed_monthly_cost_history": [],
    # Revenue the owner wants each month, in toman. 0 means no target.
    "monthly_revenue_target": 0,
    # «تحلیل مشتریان»: a customer's metric is "stable" while it moved by no more
    # than this many percent against the comparison month (1-50).
    "customer_change_threshold": 10,
    # Users created with «validity from first connection» that still have not
    # connected after this many days are deleted automatically and their volume
    # goes back to the reseller; the owner is warned `onhold_warn_days` days
    # before it happens.
    "onhold_cleanup_days": 60,
    "onhold_warn_days": 7,
    "monitoring": MONITORING_DEFAULTS,
}


def _read() -> dict:
    global _settings_cache, _settings_cache_time
    now = time.time()
    if _settings_cache is not None and now - _settings_cache_time < _SETTINGS_CACHE_TTL:
        return dict(_settings_cache)

    data = dict(DEFAULTS)
    try:
        if os.path.exists(SETTINGS_PATH):
            with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                stored = json.load(f) or {}
            for key in DEFAULTS:
                if key in stored:
                    data[key] = stored[key]
    except Exception:
        pass
    _settings_cache = dict(data)
    _settings_cache_time = now
    return data


def merge_monitoring(saved, defaults: dict | None = None) -> dict:
    """`saved` laid over the monitoring defaults, key by key.

    Only keys the defaults know survive, and a saved value of the wrong type
    (a string where a number belongs) falls back to the default, so a
    hand-edited or older settings.json can never break the evaluators. Lists
    are replaced as a whole; dicts are merged recursively."""
    base = copy.deepcopy(MONITORING_DEFAULTS if defaults is None else defaults)
    if not isinstance(saved, dict):
        return base
    for key, default in base.items():
        if key not in saved:
            continue
        value = saved[key]
        if isinstance(default, dict):
            base[key] = merge_monitoring(value, default)
        elif isinstance(default, bool):
            if isinstance(value, bool):
                base[key] = value
        elif isinstance(default, (int, float)):
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                base[key] = value
        elif isinstance(default, list):
            if isinstance(value, list):
                base[key] = copy.deepcopy(value)
        elif key == "notify":
            # A rule's Telegram level; anything else keeps the default.
            if value in NOTIFY_LEVELS:
                base[key] = value
        else:
            base[key] = value
    return base


def get_monitoring_settings() -> dict:
    return merge_monitoring(_read().get("monitoring"))


def update_monitoring_settings(patch: dict) -> dict:
    """Merge an already-validated partial change in and save it. Bumps `rev`
    when something the agents are told changed."""
    current = get_monitoring_settings()
    merged = merge_monitoring(_deep_update(copy.deepcopy(current), patch))
    agent_keys = ("interval_s", "top_interval_s", "docker_interval_s")
    if any(merged[k] != current[k] for k in agent_keys):
        merged["rev"] = int(current.get("rev", 0)) + 1
    update_settings({"monitoring": merged})
    return get_monitoring_settings()


def _deep_update(target: dict, patch: dict) -> dict:
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _deep_update(target[key], value)
        else:
            target[key] = value
    return target


def get_settings() -> dict:
    data = _read()
    data["has_logo"] = os.path.exists(LOGO_PATH)
    return data


def update_settings(patch: dict) -> dict:
    global _settings_cache, _settings_cache_time
    with _lock:
        data = _read()
        for key in DEFAULTS:
            if key in patch and patch[key] is not None:
                data[key] = patch[key]
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = SETTINGS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, SETTINGS_PATH)
        # Invalidate cache so next read picks up the new file
        _settings_cache = None
        _settings_cache_time = 0
    return get_settings()


def parse_black_friday_end(value) -> datetime | None:
    """The theme's end as an aware datetime, or None when it is unusable.
    A value without an offset is read as Tehran time, the panel's zone."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        end = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if end.tzinfo is None:
        end = end.replace(tzinfo=TEHRAN)
    return end


def black_friday_state(data: dict | None = None) -> dict:
    data = data if data is not None else _read()
    end = parse_black_friday_end(data.get("black_friday_ends_at"))
    active = bool(data.get("black_friday_enabled")) and end is not None and (
        end > datetime.now(timezone.utc)
    )
    return {
        "active": active,
        "ends_at": end.isoformat() if end else None,
    }


def get_public_branding() -> dict:
    data = _read()
    return {
        "login_title": data.get("login_title") or "MIT Panel",
        "has_logo": os.path.exists(LOGO_PATH),
        "black_friday": black_friday_state(data),
        **({"christmas_enabled": True} if data.get("christmas_enabled") is True else {}),
    }


def get_node_names() -> dict[str, dict[str, str]]:
    names = _read().get("node_names")
    return dict(names) if isinstance(names, dict) else {}


def set_panel_node_names(panel_id: int, names: dict[str, str]) -> dict[str, str]:
    """Replace one panel's node names. Blank names are dropped, which puts
    the node's Marzban name back."""
    cleaned = {
        str(key): str(name).strip()[:64]
        for key, name in names.items()
        if isinstance(name, str) and name.strip()
    }
    all_names = get_node_names()
    all_names[str(panel_id)] = cleaned
    if not cleaned:
        all_names.pop(str(panel_id), None)
    update_settings({"node_names": all_names})
    return cleaned


def save_logo(content: bytes) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(LOGO_PATH, "wb") as f:
        f.write(content)


def get_logo_path():
    return LOGO_PATH if os.path.exists(LOGO_PATH) else None


def logo_media_type() -> str:
    path = get_logo_path()
    if not path:
        return "application/octet-stream"
    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except Exception:
        return "image/png"
    if head.startswith(b"\x89PNG"):
        return "image/png"
    if head.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if head.startswith(b"GIF8"):
        return "image/gif"
    if head[:4] == b"RIFF" and b"WEBP" in head:
        return "image/webp"
    if head.startswith(b"<svg") or head.startswith(b"<?xml"):
        return "image/svg+xml"
    return "image/png"
