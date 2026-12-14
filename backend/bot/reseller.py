"""The «نماینده» (reseller) tier: a sub-admin who runs sub-admins of their own.

A reseller is an ordinary row in `admins` that the superadmin promoted. They
keep logging in as role "admin"; whether someone is a reseller is read from
these tables on every request, never from their JWT, so revoking takes effect
on the very next call.

Members are other sub-admins attached to a reseller. Everything a reseller can
do reaches a member only through `reseller_members` with the reseller's own id
(`member_of`), so no id a caller names can reach someone else's admin.

Billing is "billed later": every GB a reseller hands out is recorded in
`reseller_grants` and invoiced to them once a week
(backend/bot/reseller_billing.py). A metered reseller is billed for real usage
instead (backend/bot/reseller_metering.py).

The safety rule of this module: with no reseller rows, nothing here changes
what any other code does. Every function the rest of the panel calls from a
hook returns "not a reseller / not a member" in that case.
"""

from __future__ import annotations

import asyncio
import html
import logging
import math
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone

from backend.bot import db
from backend.bot.consumption_ledger import transaction
from backend.utils import reseller_logos

logger = logging.getLogger(__name__)

GB = 1024**3

STATUS_ACTIVE = "active"
STATUS_REVOKED = "revoked"
THEMES = ("purple", "green", "blue", "gray")  # never red: that is the alert colour
SLUG_RE = re.compile(r"[a-z0-9-]{3,32}", re.ASCII)
CODE_RE = re.compile(r"[A-Z0-9_-]{3,24}", re.ASCII)
BRAND_MAX = 40
HOLDER_MAX = 60
MAX_GB = 100_000
MAX_PRICE = 100_000_000
MAX_MEMBERS = 1000
MAX_CODES = 200
# bf_enabled / bf_ends_at are the old per-reseller occasion; nothing reads them
# any more (`inherit_occasions` replaced it) and no screen sets them, but they
# are still accepted so a client that predates the change does not break.
SETTING_KEYS = (
    "brand_name", "theme", "bf_enabled", "bf_ends_at", "inherit_occasions",
    "card_number", "card_holder", "min_gb", "max_gb", "price_per_gb",
)
# reseller_grants.invoice_id of a grant that metered billing already covers.
METERED_COVERED = 0

_PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


class ResellerError(Exception):
    """Refused; nothing changed. `code` picks the HTTP status and the bot text."""

    STATUS = {"invalid": 400, "forbidden": 403, "not_found": 404, "conflict": 409, "upstream": 502}

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message

    @property
    def status_code(self) -> int:
        return self.STATUS.get(self.code, 400)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ------------------------------------------------------------------ plumbing


def _read(sql: str, params: tuple = (), *, one: bool = False):
    """A read that treats "tables not created yet" as "nothing there".

    This is what the hooks in the rest of the panel call, and some of them run
    before init_db() has (a bot-less install, a test): they must degrade to
    today's behaviour, never raise."""
    try:
        with closing(db._connect()) as conn:
            cur = conn.execute(sql, params)
            return cur.fetchone() if one else cur.fetchall()
    except sqlite3.OperationalError as exc:
        logger.debug("reseller read skipped: %s", exc)
        return None if one else []


def _dict(row) -> dict | None:
    return dict(row) if row is not None else None


_RESELLER_SELECT = (
    "SELECT r.*, a.username AS username, a.panel AS own_panel, "
    "COALESCE(a.is_active, 1) AS admin_active, "
    "COALESCE(a.telegram_id, r.telegram_id) AS telegram_id_effective "
    "FROM resellers r JOIN admins a ON a.id = r.admin_id "
)


def _reseller(row) -> dict | None:
    out = _dict(row)
    if out is None:
        return None
    out["telegram_id"] = out.pop("telegram_id_effective", out.get("telegram_id"))
    return out


def public_view(reseller: dict) -> dict:
    """A reseller row with the bot token replaced by `has_token`."""
    out = {k: v for k, v in reseller.items() if k != "bot_token"}
    out["has_token"] = bool(reseller.get("bot_token"))
    return out


def _admin_clause(admin) -> tuple[str, tuple]:
    if isinstance(admin, int):
        return "a.id = ?", (admin,)
    return "a.username = ?", (str(admin),)


# ------------------------------------------------------------------ reading


def get(admin_id: int) -> dict | None:
    """The reseller row, active or revoked."""
    return _reseller(_read(_RESELLER_SELECT + "WHERE r.admin_id = ?", (admin_id,), one=True))


def get_active(admin_id: int) -> dict | None:
    row = get(admin_id)
    return row if row and row["status"] == STATUS_ACTIVE else None


def active_by_username(username: str) -> dict | None:
    """The active reseller behind a panel login, or None. This is what
    `get_current_reseller` asks on every request."""
    row = _reseller(_read(
        _RESELLER_SELECT + "WHERE a.username = ? AND r.status = 'active' "
        "AND COALESCE(a.is_active, 1) = 1",
        (username,), one=True,
    ))
    return row


def get_by_slug(slug: str) -> dict | None:
    if not isinstance(slug, str) or not SLUG_RE.fullmatch(slug):
        return None
    return _reseller(_read(
        _RESELLER_SELECT + "WHERE r.slug = ? AND r.status = 'active'", (slug,), one=True
    ))


# The `/r/<slug>/` middleware asks this for every request under that prefix, so
# the answer is kept for a short while. Anything that changes which slugs are
# live (grant, revoke, a new slug) forgets it at once; the TTL only covers a
# change made behind this process's back.
SLUG_CACHE_TTL = 30.0
_SLUG_CACHE_MAX = 512
_slug_cache: dict[str, tuple[float, bool]] = {}


def forget_slug_cache() -> None:
    _slug_cache.clear()


def slug_is_active(slug: str) -> bool:
    """Whether `slug` belongs to an active reseller (cached, never raises)."""
    now = time.monotonic()
    hit = _slug_cache.get(slug)
    if hit is not None and hit[0] > now:
        return hit[1]
    try:
        live = get_by_slug(slug) is not None
    except Exception:
        logger.exception("could not look up the reseller slug")
        return False  # not remembered: the next request asks again
    if len(_slug_cache) >= _SLUG_CACHE_MAX:
        _slug_cache.clear()  # a probe of random slugs must not grow it for good
    _slug_cache[slug] = (now + SLUG_CACHE_TTL, live)
    return live


def list_resellers(*, include_revoked: bool = False) -> list[dict]:
    sql = (
        "SELECT r.*, a.username AS username, a.panel AS own_panel, "
        "COALESCE(a.is_active, 1) AS admin_active, "
        "COALESCE(a.telegram_id, r.telegram_id) AS telegram_id_effective, "
        "(SELECT COUNT(*) FROM reseller_members m WHERE m.reseller_id = r.admin_id) AS member_count "
        "FROM resellers r JOIN admins a ON a.id = r.admin_id "
    )
    if not include_revoked:
        sql += "WHERE r.status = 'active' "
    sql += "ORDER BY a.username"
    return [_reseller(r) for r in _read(sql)]


def reseller_of_admin(admin) -> dict | None:
    """The active reseller this admin (id or username) is a member of."""
    clause, params = _admin_clause(admin)
    return _reseller(_read(
        "SELECT r.*, ra.username AS username, ra.panel AS own_panel, "
        "COALESCE(ra.is_active, 1) AS admin_active, "
        "COALESCE(ra.telegram_id, r.telegram_id) AS telegram_id_effective "
        "FROM reseller_members m "
        "JOIN admins a ON a.id = m.admin_id "
        "JOIN resellers r ON r.admin_id = m.reseller_id AND r.status = 'active' "
        "JOIN admins ra ON ra.id = r.admin_id "
        f"WHERE {clause}",
        params, one=True,
    ))


def is_member(admin) -> bool:
    return reseller_of_admin(admin) is not None


def may_use_slug(username: str, slug: str) -> bool:
    """Whether this panel login belongs under `/r/<slug>/`: the reseller who
    owns that slug, or one of that reseller's members. Nobody else does, the
    superadmin (who is no `admins` row) included."""
    owner = reseller_of_admin(username)
    if owner is not None:
        return owner.get("slug") == slug
    own = active_by_username(username)
    return own is not None and own.get("slug") == slug


def is_reseller(admin) -> bool:
    clause, params = _admin_clause(admin)
    return _read(
        "SELECT 1 FROM resellers r JOIN admins a ON a.id = r.admin_id "
        f"WHERE r.status = 'active' AND {clause}",
        params, one=True,
    ) is not None


def taken_admin_ids() -> set[int]:
    """Admins that are already an active reseller or a reseller's member."""
    rows = _read(
        "SELECT admin_id FROM resellers WHERE status = 'active' "
        "UNION SELECT admin_id FROM reseller_members"
    )
    return {int(r["admin_id"]) for r in rows}


def member_telegram_ids() -> set[int]:
    rows = _read(
        "SELECT DISTINCT a.telegram_id AS tid FROM reseller_members m "
        "JOIN resellers r ON r.admin_id = m.reseller_id AND r.status = 'active' "
        "JOIN admins a ON a.id = m.admin_id WHERE a.telegram_id IS NOT NULL"
    )
    return {int(r["tid"]) for r in rows}


def is_member_telegram(telegram_id: int | None) -> bool:
    if telegram_id is None:
        return False
    return _read(
        "SELECT 1 FROM reseller_members m "
        "JOIN resellers r ON r.admin_id = m.reseller_id AND r.status = 'active' "
        "JOIN admins a ON a.id = m.admin_id WHERE a.telegram_id = ? LIMIT 1",
        (int(telegram_id),), one=True,
    ) is not None


def reseller_of_telegram(telegram_id: int | None) -> dict | None:
    """The active reseller whose member owns this Telegram account, or None.

    A Telegram account may own several panels; if any of them is attached to a
    reseller the account is that reseller's member (the earliest attachment
    wins when, against the rules, two resellers hold one account)."""
    if telegram_id is None:
        return None
    return _reseller(_read(
        "SELECT r.*, ra.username AS username, ra.panel AS own_panel, "
        "COALESCE(ra.is_active, 1) AS admin_active, "
        "COALESCE(ra.telegram_id, r.telegram_id) AS telegram_id_effective "
        "FROM reseller_members m "
        "JOIN admins a ON a.id = m.admin_id "
        "JOIN resellers r ON r.admin_id = m.reseller_id AND r.status = 'active' "
        "JOIN admins ra ON ra.id = r.admin_id "
        "WHERE a.telegram_id = ? ORDER BY m.attached_at, a.id LIMIT 1",
        (int(telegram_id),), one=True,
    ))


def topup_redirect_bot(panel_username: str) -> str | None:
    """The reseller bot a member must use to top up, or None (today's flow).

    Only a member whose reseller has a bot that is switched on and has a known
    username is redirected; everyone else buys through the main bot as ever."""
    row = _read(
        "SELECT r.bot_username AS bot FROM admins a "
        "JOIN reseller_members m ON m.admin_id = a.id "
        "JOIN resellers r ON r.admin_id = m.reseller_id AND r.status = 'active' "
        "WHERE a.username = ? AND r.bot_enabled = 1 "
        "AND r.bot_username IS NOT NULL AND r.bot_username <> ''",
        (panel_username,), one=True,
    )
    return row["bot"] if row else None


_MEMBER_SELECT = (
    "SELECT a.id AS admin_id, a.username AS username, a.panel AS panel, "
    "COALESCE(a.is_active, 1) AS is_active, COALESCE(a.traffic, 0) AS traffic, "
    "COALESCE(a.initial_traffic, 0) AS initial_traffic, a.telegram_id AS telegram_id, "
    "a.expiry_date AS expiry_date, a.suspended_reason AS suspended_reason, "
    "m.attached_at AS attached_at, m.reseller_id AS reseller_id "
    "FROM reseller_members m JOIN admins a ON a.id = m.admin_id "
)


def members(reseller_id: int) -> list[dict]:
    rows = [dict(r) for r in _read(
        _MEMBER_SELECT + "WHERE m.reseller_id = ? ORDER BY a.username", (reseller_id,)
    )]
    if not rows:
        return rows
    locks = {r["admin_username"]: r["reason"] for r in _read("SELECT admin_username, reason FROM admin_locks")}
    ids = [r["admin_id"] for r in rows]
    marks = ",".join("?" * len(ids))
    activity = {
        r["admin_id"]: r["last"] for r in _read(
            "SELECT admin_id, MAX(hour) AS last FROM admin_usage_hourly "
            f"WHERE used > 0 AND admin_id IN ({marks}) GROUP BY admin_id", tuple(ids),
        )
    }
    counts = {
        r["owner"]: r["n"] for r in _read(
            "SELECT owner, COUNT(*) AS n FROM marzban_users GROUP BY owner"
        )
    }
    for row in rows:
        row["is_active"] = bool(row["is_active"])
        row["locked"] = row["username"] in locks
        row["lock_reason"] = locks.get(row["username"])
        row["last_activity"] = activity.get(row["admin_id"])
        # What MIT Panel has accounted to them; Marzban itself is not asked.
        row["users_count"] = counts.get(row["username"], 0)
        row["used_traffic"] = max(row["initial_traffic"] - row["traffic"], 0)
    return rows


def members_of_telegram(reseller_id: int, telegram_id: int | None) -> list[dict]:
    """The panels of THIS reseller that a Telegram account owns (what that
    person sees in the reseller's bot). Another reseller's panels, and panels
    that belong to nobody's reseller, are not in it."""
    if telegram_id is None:
        return []
    rows = [dict(r) for r in _read(
        _MEMBER_SELECT + "WHERE m.reseller_id = ? AND a.telegram_id = ? ORDER BY a.username",
        (reseller_id, int(telegram_id)),
    )]
    for row in rows:
        row["is_active"] = bool(row["is_active"])
        row["locked"] = db.get_admin_lock(row["username"]) is not None
    return rows


def note_bot_user(reseller_id: int, telegram_id: int) -> bool:
    """Remember that this Telegram account has started THIS reseller's bot.
    True only the first time, which is when the reseller is told; the insert
    is one statement, so two simultaneous /starts cannot both be "the first"."""
    with transaction() as conn:
        done = conn.execute(
            "INSERT OR IGNORE INTO reseller_bot_users (reseller_id, telegram_id, first_seen_at) VALUES (?, ?, ?)",
            (reseller_id, int(telegram_id), _now()),
        )
        return done.rowcount == 1


def member_of(reseller_id: int, member_id: int) -> dict | None:
    """One member of THIS reseller, or None. Every member endpoint resolves
    through here: a member of anyone else, or a non-member, is simply absent."""
    row = _read(
        _MEMBER_SELECT + "WHERE m.reseller_id = ? AND m.admin_id = ?",
        (reseller_id, member_id), one=True,
    )
    return _dict(row)


def allowed_panels(reseller_id: int) -> list[str]:
    """Panels the reseller may create sub-admins on; their own panel when the
    superadmin assigned none."""
    rows = _read(
        "SELECT panel_name FROM reseller_panels WHERE reseller_id = ? ORDER BY panel_name",
        (reseller_id,),
    )
    if rows:
        return [r["panel_name"] for r in rows]
    own = _read("SELECT panel FROM admins WHERE id = ?", (reseller_id,), one=True)
    return [own["panel"]] if own and own["panel"] else []


def stats(reseller_id: int) -> dict:
    rows = members(reseller_id)
    pending = _read(
        "SELECT COALESCE(SUM(bytes), 0) AS b FROM reseller_grants "
        "WHERE reseller_id = ? AND invoice_id IS NULL",
        (reseller_id,), one=True,
    )
    return {
        "members": len(rows),
        "active_members": sum(1 for r in rows if r["is_active"] and not r["locked"]),
        "locked_members": sum(1 for r in rows if r["locked"]),
        "disabled_members": sum(1 for r in rows if not r["is_active"]),
        "members_remaining_bytes": sum(max(r["traffic"], 0) for r in rows),
        "uninvoiced_grant_bytes": int(pending["b"]) if pending else 0,
    }


def invoices_for(telegram_id: int | None, limit: int = 100) -> list[dict]:
    """Invoices addressed to a Telegram id, newest first: what the superadmin
    billed a reseller (the weekly grant invoices among them)."""
    if not telegram_id:
        return []
    rows = _read(
        "SELECT id, amount, description, due_at, status, created_at, paid_at, week_stamp, "
        "admin_username, usage_gb, traffic_gb FROM invoices WHERE telegram_id = ? "
        "ORDER BY id DESC LIMIT ?",
        (int(telegram_id), int(limit)),
    )
    return [dict(r) for r in rows]


# ------------------------------------------------------------------ branding


def _bf_state(reseller: dict) -> dict:
    """The occasion a reseller's members are shown. A reseller that opted in
    (`inherit_occasions`) shows exactly what the main panel shows; one that did
    not shows none. The old per-reseller switch (bf_enabled/bf_ends_at) is no
    longer read."""
    if not reseller.get("inherit_occasions"):
        return {"enabled": False, "ends_at": None}
    from backend.utils.settings_store import black_friday_state

    main = black_friday_state()
    return {"enabled": bool(main["active"]), "ends_at": main["ends_at"]}


def occasion_discount_percent(reseller: dict) -> int:
    """How many percent cheaper the reseller's own price list is while the main
    occasion runs, 0 when it is not inherited or not running. It is the main
    event's discount: the event's price per GB against the main bot's normal
    one, rounded and kept within 0..90."""
    if not reseller.get("inherit_occasions"):
        return 0
    from backend.bot import black_friday
    from backend.utils.settings_store import black_friday_state

    if not black_friday_state()["active"]:
        return 0
    try:
        normal = float(db.get_setting("price_per_gb") or 0)
    except (TypeError, ValueError, sqlite3.OperationalError):
        return 0
    if not math.isfinite(normal) or normal <= 0:
        return 0
    percent = round((1 - black_friday.BF_PRICE_PER_GB / normal) * 100)
    return max(0, min(90, percent))


def _branding(reseller: dict) -> dict:
    name = reseller.get("logo_file")
    has_logo = reseller_logos.path_for(name) is not None
    version = name.split("-", 1)[1].split(".", 1)[0] if name and "-" in name else "0"
    return {
        "brand_name": reseller.get("brand_name") or reseller.get("username"),
        "has_logo": has_logo,
        "logo_url": f"/dashboard/reseller-logo/{reseller['slug']}?v={version}" if has_logo else None,
        "theme": reseller.get("theme") or "purple",
        "bf": _bf_state(reseller),
    }


def branding_of(reseller: dict) -> dict:
    """The branding block for an already-loaded reseller row."""
    return _branding(reseller)


def branding_for_slug(slug: str) -> dict | None:
    row = get_by_slug(slug)
    return _branding(row) if row else None


def branding_for_admin(admin) -> dict | None:
    """What a member (or the reseller themselves) is shown instead of MIT's
    own look; None for everyone else."""
    clause, params = _admin_clause(admin)
    row = reseller_of_admin(admin)
    if row is None:
        row = _reseller(_read(
            _RESELLER_SELECT + f"WHERE r.status = 'active' AND {clause}", params, one=True
        ))
    return _branding(row) if row else None


def dashboard_context(admin_id: int) -> dict | None:
    """The extra keys of the sub-admin dashboard for a member or a reseller;
    None for every other admin, whose payload therefore stays untouched."""
    owner = reseller_of_admin(admin_id)
    if owner is not None:
        return {"member": True, "branding": _branding(owner)}
    own = get_active(admin_id)
    if own is not None:
        return {"reseller": True, "branding": _branding(own)}
    return None


def _login_link(value, slug: str) -> str | None:
    """`<origin>/r/<slug>/login` for one configured panel address, or None when
    it is not an http(s) address. Only the origin is used."""
    from urllib.parse import urlsplit

    parts = urlsplit(str(value or "").strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}/r/{slug}/login"


def login_links(slug: str) -> list[str]:
    """The login addresses to hand a reseller: `<origin>/r/<slug>/login`, one
    for each host the settings know a panel address on (end users' first). Only
    the origin of those addresses is used, so the panel's own URL path never
    appears in a reseller's link."""
    from backend.bot.config import bot_config
    from backend.utils.settings_store import DEFAULTS, get_settings

    settings = get_settings()
    values = [
        (settings.get(key) or DEFAULTS.get(key) or "")
        for key in ("bot_panel_login_direct_url", "bot_panel_login_vpn_url", "bot_panel_link_url")
    ]
    if not any(str(v).strip() for v in values):
        values.append(bot_config.panel_link_url)
    links: list[str] = []
    for value in values:
        link = _login_link(value, slug)
        if link and link not in links:
            links.append(link)
    return links


def login_buttons(slug: str) -> list[tuple[str, str]]:
    """The login addresses of `login_links` as (label, url) for the link
    buttons of a reseller's bot, labelled and ordered like the main bot's
    `panel_login_kb` (VPN first, then direct). The address is always the
    reseller's `/r/<slug>/login`, never the panel's own path.

    Identical addresses are offered once. When neither of the two settings
    gives an address, the general panel link is used, under one generic label.
    The general link is not offered next to them, as the main bot does not."""
    from backend.bot import texts
    from backend.bot.config import bot_config
    from backend.utils.settings_store import DEFAULTS, get_settings

    settings = get_settings()

    def configured(key: str) -> str:
        return str(settings.get(key) or DEFAULTS.get(key) or "").strip()

    buttons: list[tuple[str, str]] = []
    for label, key in (
        (texts.BTN_PANEL_LOGIN_VPN, "bot_panel_login_vpn_url"),
        (texts.BTN_PANEL_LOGIN_DIRECT, "bot_panel_login_direct_url"),
    ):
        link = _login_link(configured(key), slug)
        if link and all(link != url for _, url in buttons):
            buttons.append((label, link))
    if not buttons:
        link = _login_link(configured("bot_panel_link_url") or bot_config.panel_link_url, slug)
        if link:
            buttons.append((texts.BTN_RB_LOGIN, link))
    return buttons


# ------------------------------------------------------------------ validation


def _clean_text(value, name: str, limit: int, *, minimum: int = 1) -> str:
    if not isinstance(value, str):
        raise ResellerError("invalid", f"{name} must be text")
    value = value.strip()
    if not minimum <= len(value) <= limit:
        raise ResellerError("invalid", f"{name} must be {minimum}-{limit} characters")
    if any(ord(ch) < 32 for ch in value) or "<" in value or ">" in value:
        raise ResellerError("invalid", f"{name} contains characters that are not allowed")
    return value


def _clean_card(value) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    digits = re.sub(r"[\s-]", "", str(value).translate(_PERSIAN_DIGITS))
    if not digits.isascii() or not digits.isdigit() or not 12 <= len(digits) <= 19:
        raise ResellerError("invalid", "card_number must be 12-19 digits")
    return " ".join(digits[i : i + 4] for i in range(0, len(digits), 4))


def _clean_number(value, name: str, low: float, high: float) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ResellerError("invalid", f"{name} must be a number")
    value = float(value)
    if not math.isfinite(value) or not low <= value <= high:
        raise ResellerError("invalid", f"{name} must be between {low:g} and {high:g}")
    return value


def clean_gb(value, name: str = "gb", *, allow_zero: bool = False) -> float:
    number = _clean_number(value, name, 0 if allow_zero else 1e-9, MAX_GB)
    if number is None:
        raise ResellerError("invalid", f"{name} is required")
    return number


def _clean_end(value) -> str | None:
    from backend.utils.settings_store import parse_black_friday_end

    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    end = parse_black_friday_end(value)
    if end is None:
        raise ResellerError("invalid", "bf_ends_at must be an ISO 8601 date")
    return end.isoformat()


def clean_slug(value) -> str:
    if not isinstance(value, str) or not SLUG_RE.fullmatch(value):
        raise ResellerError("invalid", "slug must be 3-32 characters of a-z, 0-9 and -")
    return value


def clean_code(value) -> str:
    code = str(value or "").strip().upper()
    if not CODE_RE.fullmatch(code):
        raise ResellerError("invalid", "code must be 3-24 characters of A-Z, 0-9, _ and -")
    return code


def clean_percent(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 90:
        raise ResellerError("invalid", "percent must be a whole number from 1 to 90")
    return value


def _make_slug(conn, username: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", username.lower()).strip("-")[:28] or "reseller"
    if len(base) < 3:
        base = f"{base}-rs"
    slug, n = base, 1
    while conn.execute("SELECT 1 FROM resellers WHERE slug = ?", (slug,)).fetchone():
        n += 1
        slug = f"{base}-{n}"
    return slug


def _validated_panels(conn, names) -> list[str]:
    names = [n for n in dict.fromkeys(names or []) if isinstance(n, str) and n]
    if not names:
        raise ResellerError("invalid", "At least one panel is required")
    marks = ",".join("?" * len(names))
    found = {
        r["name"] for r in conn.execute(
            f"SELECT name FROM panels WHERE panel_type = 'marzban' AND is_active = 1 AND name IN ({marks})",
            tuple(names),
        )
    }
    missing = [n for n in names if n not in found]
    if missing:
        raise ResellerError("invalid", f"Not an active Marzban panel: {', '.join(missing)}")
    return names


def _other_billing_mode(conn, admin) -> str | None:
    """Which billing mode already owns this admin, if any. Members must be on
    plain prepaid volume: the reseller's own ledger is their only billing."""
    try:
        metered = conn.execute(
            "SELECT 1 FROM metered_accounts WHERE admin_id = ? AND enabled = 1", (admin["id"],)
        ).fetchone()
        if metered:
            return "metered"
        if conn.execute(
            "SELECT 1 FROM consumption_accounts WHERE admin_id = ?", (admin["id"],)
        ).fetchone():
            return "consumption"
        weekly = conn.execute(
            "SELECT 1 FROM weekly_payment WHERE username = ? AND enabled = 1", (admin["username"],)
        ).fetchone()
        if weekly:
            return "weekly credit"
    except sqlite3.OperationalError:
        return None
    return None


# ------------------------------------------------------------------ promoting


def grant_reseller(
    admin_id: int,
    *,
    panels: list[str],
    granted_by: int | None = None,
    bot_token: str | None = None,
    bot_username: str | None = None,
) -> dict:
    """Promote a sub-admin. Re-promoting a revoked reseller keeps their branding,
    slug, settings and ledger; their members are not brought back."""
    with transaction() as conn:
        admin = conn.execute("SELECT * FROM admins WHERE id = ?", (admin_id,)).fetchone()
        if admin is None:
            raise ResellerError("not_found", "No such admin")
        if conn.execute("SELECT 1 FROM reseller_members WHERE admin_id = ?", (admin_id,)).fetchone():
            raise ResellerError("conflict", "This admin is a member of a reseller; detach them first")
        existing = conn.execute("SELECT status FROM resellers WHERE admin_id = ?", (admin_id,)).fetchone()
        if existing and existing["status"] == STATUS_ACTIVE:
            raise ResellerError("conflict", "This admin is already a reseller")
        chosen = _validated_panels(conn, panels)
        now = _now()
        has_bot = bool(bot_token and bot_username)
        if existing:
            conn.execute(
                "UPDATE resellers SET status = 'active', telegram_id = ?, granted_by = ?, granted_at = ?, "
                "bot_token = ?, bot_username = ?, bot_enabled = ?, updated_at = ? WHERE admin_id = ?",
                (admin["telegram_id"], granted_by, now, bot_token if has_bot else None,
                 bot_username if has_bot else None, 1 if has_bot else 0, now, admin_id),
            )
        else:
            conn.execute(
                "INSERT INTO resellers (admin_id, telegram_id, status, brand_name, slug, theme, "
                "bot_token, bot_username, bot_enabled, granted_by, granted_at, updated_at) "
                "VALUES (?, ?, 'active', ?, ?, 'purple', ?, ?, ?, ?, ?, ?)",
                (admin_id, admin["telegram_id"], admin["username"], _make_slug(conn, admin["username"]),
                 bot_token if has_bot else None, bot_username if has_bot else None,
                 1 if has_bot else 0, granted_by, now, now),
            )
        conn.execute("DELETE FROM reseller_panels WHERE reseller_id = ?", (admin_id,))
        conn.executemany(
            "INSERT INTO reseller_panels (reseller_id, panel_name) VALUES (?, ?)",
            [(admin_id, name) for name in chosen],
        )
    forget_slug_cache()
    return get(admin_id)


def set_panels(reseller_id: int, names: list[str]) -> list[str]:
    with transaction() as conn:
        if not conn.execute(
            "SELECT 1 FROM resellers WHERE admin_id = ? AND status = 'active'", (reseller_id,)
        ).fetchone():
            raise ResellerError("not_found", "No such reseller")
        chosen = _validated_panels(conn, names)
        conn.execute("DELETE FROM reseller_panels WHERE reseller_id = ?", (reseller_id,))
        conn.executemany(
            "INSERT INTO reseller_panels (reseller_id, panel_name) VALUES (?, ?)",
            [(reseller_id, name) for name in chosen],
        )
        conn.execute("UPDATE resellers SET updated_at = ? WHERE admin_id = ?", (_now(), reseller_id))
    return chosen


def set_slug(reseller_id: int, slug: str) -> None:
    slug = clean_slug(slug)
    try:
        with transaction() as conn:
            if not conn.execute("SELECT 1 FROM resellers WHERE admin_id = ?", (reseller_id,)).fetchone():
                raise ResellerError("not_found", "No such reseller")
            conn.execute(
                "UPDATE resellers SET slug = ?, updated_at = ? WHERE admin_id = ?",
                (slug, _now(), reseller_id),
            )
    except sqlite3.IntegrityError:
        raise ResellerError("conflict", "That slug is taken") from None
    forget_slug_cache()


def set_bot(reseller_id: int, token: str | None, username: str | None) -> None:
    """Store (or, with None, remove) the reseller's bot. The caller then calls
    `reseller_runtime.apply` so the running bot follows."""
    on = bool(token and username)
    with transaction() as conn:
        done = conn.execute(
            "UPDATE resellers SET bot_token = ?, bot_username = ?, bot_enabled = ?, updated_at = ? "
            "WHERE admin_id = ? AND status = 'active'",
            (token if on else None, username if on else None, 1 if on else 0, _now(), reseller_id),
        )
        if done.rowcount != 1:
            raise ResellerError("not_found", "No such reseller")


def bot_token_in_use(token: str, *, except_reseller: int | None = None) -> bool:
    row = _read(
        "SELECT 1 FROM resellers WHERE bot_token = ? AND admin_id <> ?",
        (token, except_reseller or 0), one=True,
    )
    return row is not None


def disable_bot(reseller_id: int, token: str) -> bool:
    """Switch the bot off after Telegram refused `token`; the token stays on
    the row so the superadmin can see what failed. Matching the token means a
    replacement saved in the meantime is never switched off by the old one's
    late failure."""
    with transaction() as conn:
        done = conn.execute(
            "UPDATE resellers SET bot_enabled = 0, updated_at = ? "
            "WHERE admin_id = ? AND bot_token = ? AND bot_enabled = 1",
            (_now(), reseller_id, token),
        )
        return done.rowcount == 1


# ------------------------------------------------------------------ members


async def attach(reseller_id: int, admin_id: int, by: int | None = None) -> dict:
    """Make an existing sub-admin a member. Refused when it would break a
    billing rule: members are prepaid volume only, never metered, on
    consumption or weekly credit, and a reseller can't be someone's member."""
    from backend.bot import reseller_metering

    with closing(db._connect()) as conn:
        owner = conn.execute(
            "SELECT 1 FROM resellers WHERE admin_id = ? AND status = 'active'", (reseller_id,)
        ).fetchone()
        if owner is None:
            raise ResellerError("not_found", "No such reseller")
        admin = conn.execute("SELECT * FROM admins WHERE id = ?", (admin_id,)).fetchone()
        if admin is None:
            raise ResellerError("not_found", "No such admin")
        if admin_id == reseller_id:
            raise ResellerError("invalid", "A reseller cannot be their own member")
        if conn.execute(
            "SELECT 1 FROM resellers WHERE admin_id = ? AND status = 'active'", (admin_id,)
        ).fetchone():
            raise ResellerError("conflict", "A reseller cannot be attached to another reseller")
        if conn.execute("SELECT 1 FROM reseller_members WHERE admin_id = ?", (admin_id,)).fetchone():
            raise ResellerError("conflict", "This admin already belongs to a reseller")
        mode = _other_billing_mode(conn, admin)
        if mode:
            raise ResellerError("conflict", f"This admin is on {mode} billing; turn it off first")
        member = {"admin_id": admin["id"], "username": admin["username"], "panel": admin["panel"]}

    baseline = await reseller_metering.baseline_for_attach(reseller_id, member)
    try:
        with transaction() as conn:
            conn.execute(
                "INSERT INTO reseller_members (admin_id, reseller_id, attached_at, attached_by) "
                "VALUES (?, ?, ?, ?)",
                (admin_id, reseller_id, _now(), by),
            )
            reseller_metering.add_part(conn, reseller_id, admin_id, baseline)
    except sqlite3.IntegrityError:
        raise ResellerError("conflict", "This admin already belongs to a reseller") from None
    return member_of(reseller_id, admin_id)


async def detach(reseller_id: int, admin_id: int) -> None:
    """Take a member back to the superadmin. A lock the reseller put on them
    goes with the detach: no one would be left able to lift it."""
    from backend.bot import access_lock, reseller_metering

    member = member_of(reseller_id, admin_id)
    if member is None:
        raise ResellerError("not_found", "No such member")
    readings = await reseller_metering.read_for_drop(reseller_id, [member])
    with transaction() as conn:
        reseller_metering.drop_part(conn, reseller_id, admin_id, readings.get(admin_id))
        conn.execute(
            "DELETE FROM reseller_members WHERE admin_id = ? AND reseller_id = ?",
            (admin_id, reseller_id),
        )
    await _release_reseller_lock(access_lock, member["username"])


async def _release_reseller_lock(access_lock, username: str) -> None:
    try:
        await access_lock.unlock_by_reseller(username)
    except Exception:
        logger.exception("could not release the reseller lock of %s", username)


async def revoke(reseller_id: int) -> list[str]:
    """End a reseller: their members go back to the superadmin, their bot is
    switched off, and every grant and invoice they ever had stays.

    Returns the usernames of the members that were detached."""
    from backend.bot import access_lock, reseller_metering, reseller_runtime

    row = get(reseller_id)
    if row is None or row["status"] != STATUS_ACTIVE:
        raise ResellerError("not_found", "No such active reseller")
    rows = members(reseller_id)
    readings = await reseller_metering.read_for_drop(reseller_id, rows)
    with transaction() as conn:
        for member in rows:
            reseller_metering.drop_part(conn, reseller_id, member["admin_id"], readings.get(member["admin_id"]))
        conn.execute("DELETE FROM reseller_members WHERE reseller_id = ?", (reseller_id,))
        conn.execute(
            "UPDATE resellers SET status = 'revoked', bot_enabled = 0, updated_at = ? WHERE admin_id = ?",
            (_now(), reseller_id),
        )
    forget_slug_cache()
    for member in rows:
        await _release_reseller_lock(access_lock, member["username"])
    await reseller_runtime.apply(reseller_id)
    return [m["username"] for m in rows]


def record_grant(conn, reseller_id: int, admin_id: int, byte_count: int, source: str) -> None:
    """Write one ledger row inside the caller's transaction."""
    if byte_count <= 0:
        return
    conn.execute(
        "INSERT INTO reseller_grants (reseller_id, admin_id, bytes, source, at, invoice_id) "
        "VALUES (?, ?, ?, ?, ?, NULL)",
        (reseller_id, admin_id, int(byte_count), source, _now()),
    )


def grant_volume(
    reseller_id: int, member_id: int, gb: float, *, source: str = "grant", claim=None
) -> dict:
    """Raise a member's traffic and write the ledger row in one transaction, so
    a crash can neither hand out unbilled volume nor bill volume not handed out.

    `claim(conn)`, when given, runs inside that same transaction before the
    volume moves; whatever it raises undoes everything. An approved top-up
    uses it to turn its queue row "approved" in the same breath as the grant,
    which is what makes a double tap grant exactly once.

    Deliberately not db.grant_admin_traffic: that books a free-volume sale that
    the profit report costs, and these GB are costed once, by the invoice that
    bills them to the reseller."""
    gb = clean_gb(gb)
    amount = int(gb * GB)
    if amount <= 0:
        raise ResellerError("invalid", "gb is too small")
    with transaction() as conn:
        member = conn.execute(
            "SELECT a.id, a.username, a.traffic FROM reseller_members m "
            "JOIN admins a ON a.id = m.admin_id "
            "JOIN resellers r ON r.admin_id = m.reseller_id AND r.status = 'active' "
            "WHERE m.reseller_id = ? AND m.admin_id = ?",
            (reseller_id, member_id),
        ).fetchone()
        if member is None:
            raise ResellerError("not_found", "No such member")
        if int(member["traffic"] or 0) + amount > 2**63 - 1:
            raise ResellerError("invalid", "gb is too large")
        if claim is not None:
            claim(conn)
        conn.execute(
            "UPDATE admins SET traffic = COALESCE(traffic, 0) + ?, "
            "initial_traffic = COALESCE(initial_traffic, 0) + ? WHERE id = ?",
            (amount, amount, member_id),
        )
        record_grant(conn, reseller_id, member_id, amount, source)
        new_traffic = int(member["traffic"] or 0) + amount
    try:
        db.clear_warning_bucket(member["username"])  # the low-volume warning may fire again
    except Exception:
        logger.debug("could not clear the warning bucket of %s", member["username"], exc_info=True)
    return {"username": member["username"], "new_traffic_bytes": new_traffic, "added_bytes": amount}


async def create_member(
    reseller_id: int,
    *,
    username: str,
    password: str,
    panel: str,
    gb: float,
    telegram_id: int | None = None,
    expiry_days: int | None = None,
) -> dict:
    """Create a brand-new sub-admin for the reseller on one of THEIR panels,
    through the same path the superadmin's bot uses (`panel_client.create_admin`:
    Marzban admin + MIT Panel row), then attach it and record the initial GB as
    a grant."""
    from backend.bot import panel_client, reseller_metering, validation

    row = get_active(reseller_id)
    if row is None:
        raise ResellerError("not_found", "No such reseller")
    if panel not in allowed_panels(reseller_id):
        raise ResellerError("forbidden", "That panel is not assigned to you")
    if not validation.is_valid_username(username):
        raise ResellerError("invalid", "Username may only use English letters, digits, _ . - (3-50 characters)")
    if not validation.is_strong_password(password):
        raise ResellerError("invalid", "Password must be 8-100 characters with a letter and a digit")
    gb = clean_gb(gb, "gb", allow_zero=True)
    if len(members(reseller_id)) >= MAX_MEMBERS:
        raise ResellerError("conflict", "Member limit reached")
    if _read("SELECT 1 FROM admins WHERE lower(username) = lower(?)", (username,), one=True):
        raise ResellerError("conflict", "That username is already taken")

    try:
        await panel_client.create_admin(
            username=username, password=password, panel=panel,
            traffic_gb=gb, expiry_days=expiry_days, telegram_id=telegram_id,
        )
    except panel_client.PanelClientError as exc:
        raise ResellerError("upstream", str(exc)) from exc

    amount = int(gb * GB)
    with transaction() as conn:
        created = conn.execute("SELECT id FROM admins WHERE username = ?", (username,)).fetchone()
        if created is None:
            raise ResellerError("upstream", "The admin was created but could not be found; contact support")
        conn.execute(
            "INSERT INTO reseller_members (admin_id, reseller_id, attached_at, attached_by) "
            "VALUES (?, ?, ?, ?)",
            (created["id"], reseller_id, _now(), reseller_id),
        )
        # A new Marzban admin has used nothing yet: its counter starts at zero.
        reseller_metering.add_part(conn, reseller_id, created["id"], 0)
        record_grant(conn, reseller_id, created["id"], amount, "create")
    announce_member_created(row, username=username, password=password, panel=panel, gb=gb)
    return member_of(reseller_id, created["id"])


# Pending "a member was created" notices; held so asyncio cannot drop a task
# that nothing awaits.
_notice_tasks: set[asyncio.Task] = set()


def announce_member_created(row: dict, *, username: str, password: str, panel: str, gb: float) -> None:
    """Tell every superadmin, in the main bot, which login a reseller just made.

    Fire and forget: it runs in its own task, a failure is only logged, and it
    can neither fail nor slow the creation it follows. `create_member` is the
    one place every creation goes through, so every entrance gets it."""
    try:
        task = asyncio.get_running_loop().create_task(
            _send_member_created_notice(
                reseller=str(row.get("username") or row.get("brand_name") or ""),
                username=username, password=password, panel=panel, gb=gb, slug=row.get("slug"),
            )
        )
    except Exception:
        logger.exception("could not schedule the new-member notice")
        return
    _notice_tasks.add(task)
    task.add_done_callback(_notice_tasks.discard)


async def _send_member_created_notice(
    *, reseller: str, username: str, password: str, panel: str, gb: float, slug: str | None = None
) -> None:
    try:
        from backend.bot import main_bot, texts
        from backend.bot.config import bot_config

        text = texts.RESELLER_MEMBER_CREATED_NOTICE.format(
            reseller=html.escape(reseller), username=html.escape(username),
            password=html.escape(password), panel=html.escape(panel), gb=f"{gb:g}",
        )
        markup = None
        if slug:
            from backend.bot.reseller_bots.keyboards import reseller_login_kb

            markup = reseller_login_kb(slug)  # their login addresses, as buttons; None when there are none
        for chat_id in bot_config.superadmin_id_list:
            sent = await main_bot.send(chat_id, text, reply_markup=markup)
            if not sent and markup is not None:
                await main_bot.send(chat_id, text)  # the buttons may be what Telegram refused: the login matters more
    except Exception:
        logger.exception("the new-member notice could not be sent")


async def lock_member(reseller_id: int, member_id: int) -> None:
    from backend.bot import access_lock

    member = member_of(reseller_id, member_id)
    if member is None:
        raise ResellerError("not_found", "No such member")
    current = db.get_admin_lock(member["username"])
    if current is not None:
        raise ResellerError("conflict", "This member is already locked")
    if not await access_lock.lock_by_reseller(member["username"]):
        raise ResellerError("conflict", "The member could not be locked")


async def unlock_member(reseller_id: int, member_id: int) -> None:
    from backend.bot import access_lock

    member = member_of(reseller_id, member_id)
    if member is None:
        raise ResellerError("not_found", "No such member")
    outcome = await access_lock.unlock_by_reseller(member["username"])
    if outcome == "not_locked":
        raise ResellerError("conflict", "This member is not locked")
    if outcome == "not_reseller_lock":
        raise ResellerError("forbidden", "This lock was not set by you")
    if outcome != "unlocked":
        raise ResellerError("upstream", "The member could not be unlocked; try again")


def set_member_active(reseller_id: int, member_id: int, active: bool) -> None:
    with transaction() as conn:
        done = conn.execute(
            "UPDATE admins SET is_active = ? WHERE id = ? AND id IN "
            "(SELECT admin_id FROM reseller_members WHERE reseller_id = ?)",
            (1 if active else 0, member_id, reseller_id),
        )
        if done.rowcount != 1:
            raise ResellerError("not_found", "No such member")


async def reset_member_password(reseller_id: int, member_id: int, new_password: str) -> None:
    """Give a member a new password on Marzban and on MIT Panel at once (the
    same two writes the bot's «تغییر رمز» ends with, without asking for the
    old one: the reseller is the one allowed to reset it)."""
    from backend.bot import validation
    from backend.db import crud, engin
    from backend.services.marzban.api import APIService as MarzbanAPI

    member = member_of(reseller_id, member_id)
    if member is None:
        raise ResellerError("not_found", "No such member")
    if not validation.is_strong_password(new_password):
        raise ResellerError("invalid", "Password must be 8-100 characters with a letter and a digit")
    if db.get_admin_lock(member["username"]) is not None:
        # While locked the local hash belongs to the lock; unlock first.
        raise ResellerError("conflict", "Unlock this member before changing their password")
    with engin.sessionLocal() as session:
        admin = crud.get_admin_by_id(session, member_id)
        panel = crud.get_panel_by_name(session, admin.panel) if admin else None
        if admin is None or panel is None or panel.panel_type != "marzban":
            raise ResellerError("invalid", "This member's panel is not a Marzban panel")
        if admin.username == panel.username:
            raise ResellerError("forbidden", "This is the panel's own service account")
        sudo = MarzbanAPI(url=panel.url, username=panel.username, password=panel.password)
        try:
            marzban_status = await sudo.update_admin_password(admin.username, new_password)
        except Exception as exc:
            raise ResellerError("upstream", f"Could not reach Marzban: {exc}") from exc
        if marzban_status != 200:
            raise ResellerError("upstream", f"Marzban rejected the password change (status {marzban_status})")
        crud.update_marzban_password(session, admin, new_password)


# ------------------------------------------------------------------ settings


def get_settings(reseller_id: int) -> dict:
    row = get(reseller_id)
    if row is None:
        raise ResellerError("not_found", "No such reseller")
    from backend.utils.settings_store import black_friday_state

    main = black_friday_state()
    return {
        "brand_name": row["brand_name"] or row["username"],
        "theme": row["theme"],
        "bf_enabled": bool(row["bf_enabled"]),
        "bf_ends_at": row["bf_ends_at"],
        "inherit_occasions": bool(row.get("inherit_occasions")),
        # Read-only: the main panel's occasion right now, whether or not this
        # reseller follows it (the settings page says so).
        "main_occasion": {"active": bool(main["active"]), "ends_at": main["ends_at"]},
        "card_number": row["card_number"],
        "card_holder": row["card_holder"],
        "min_gb": row["min_gb"],
        "max_gb": row["max_gb"],
        "price_per_gb": row["price_per_gb"],
    }


def update_settings(reseller_id: int, patch: dict) -> dict:
    """Validate and save any of SETTING_KEYS; the rest of the row is untouched."""
    unknown = set(patch) - set(SETTING_KEYS)
    if unknown:
        raise ResellerError("invalid", f"Unknown setting: {', '.join(sorted(unknown))}")
    current = get_settings(reseller_id)
    merged = dict(current)
    for key, value in patch.items():
        if key == "brand_name":
            merged[key] = _clean_text(value, "brand_name", BRAND_MAX)
        elif key == "theme":
            if value not in THEMES:
                raise ResellerError("invalid", f"theme must be one of {', '.join(THEMES)}")
            merged[key] = value
        elif key == "bf_enabled":
            if not isinstance(value, bool):
                raise ResellerError("invalid", "bf_enabled must be true or false")
            merged[key] = value
        elif key == "bf_ends_at":
            merged[key] = _clean_end(value)
        elif key == "inherit_occasions":
            if not isinstance(value, bool):
                raise ResellerError("invalid", "inherit_occasions must be true or false")
            merged[key] = value
        elif key == "card_number":
            merged[key] = _clean_card(value)
        elif key == "card_holder":
            merged[key] = None if value is None or not str(value).strip() else _clean_text(
                value, "card_holder", HOLDER_MAX, minimum=2
            )
        elif key in ("min_gb", "max_gb"):
            merged[key] = _clean_number(value, key, 0.001, MAX_GB)
        elif key == "price_per_gb":
            merged[key] = _clean_number(value, key, 0.001, MAX_PRICE)
    if merged["min_gb"] is not None and merged["max_gb"] is not None and merged["min_gb"] > merged["max_gb"]:
        raise ResellerError("invalid", "min_gb cannot be above max_gb")
    if merged["bf_enabled"] and not merged["bf_ends_at"]:
        raise ResellerError("invalid", "bf_ends_at is required while the occasion is on")
    with transaction() as conn:
        conn.execute(
            "UPDATE resellers SET brand_name = ?, theme = ?, bf_enabled = ?, bf_ends_at = ?, "
            "inherit_occasions = ?, "
            "card_number = ?, card_holder = ?, min_gb = ?, max_gb = ?, price_per_gb = ?, updated_at = ? "
            "WHERE admin_id = ?",
            (merged["brand_name"], merged["theme"], 1 if merged["bf_enabled"] else 0, merged["bf_ends_at"],
             1 if merged["inherit_occasions"] else 0,
             merged["card_number"], merged["card_holder"], merged["min_gb"], merged["max_gb"],
             merged["price_per_gb"], _now(), reseller_id),
        )
    return get_settings(reseller_id)


def set_logo(reseller_id: int, content: bytes) -> dict:
    """Validate, clean and store a logo; returns the new branding."""
    cleaned, extension = reseller_logos.sanitize(content)
    row = get_active(reseller_id)
    if row is None:
        raise ResellerError("not_found", "No such reseller")
    name = reseller_logos.save(reseller_id, cleaned, extension)
    with transaction() as conn:
        conn.execute(
            "UPDATE resellers SET logo_file = ?, updated_at = ? WHERE admin_id = ?",
            (name, _now(), reseller_id),
        )
    if row.get("logo_file") and row["logo_file"] != name:
        reseller_logos.delete(row["logo_file"])
    return _branding(get(reseller_id))


def clear_logo(reseller_id: int) -> dict:
    row = get_active(reseller_id)
    if row is None:
        raise ResellerError("not_found", "No such reseller")
    with transaction() as conn:
        conn.execute(
            "UPDATE resellers SET logo_file = NULL, updated_at = ? WHERE admin_id = ?",
            (_now(), reseller_id),
        )
    reseller_logos.delete(row.get("logo_file"))
    return _branding(get(reseller_id))


# ------------------------------------------------------------------ discount codes


def list_codes(reseller_id: int) -> list[dict]:
    return [dict(r, enabled=bool(r["enabled"])) for r in _read(
        "SELECT code, percent, enabled, uses, created_at FROM reseller_codes "
        "WHERE reseller_id = ? ORDER BY code", (reseller_id,),
    )]


def add_code(reseller_id: int, code: str, percent: int) -> dict:
    code, percent = clean_code(code), clean_percent(percent)
    try:
        with transaction() as conn:
            count = conn.execute(
                "SELECT COUNT(*) AS n FROM reseller_codes WHERE reseller_id = ?", (reseller_id,)
            ).fetchone()["n"]
            if count >= MAX_CODES:
                raise ResellerError("conflict", "Code limit reached")
            conn.execute(
                "INSERT INTO reseller_codes (reseller_id, code, percent, enabled, uses, created_at) "
                "VALUES (?, ?, ?, 1, 0, ?)",
                (reseller_id, code, percent, _now()),
            )
    except sqlite3.IntegrityError:
        raise ResellerError("conflict", "That code already exists") from None
    return next(c for c in list_codes(reseller_id) if c["code"] == code)


def update_code(reseller_id: int, code: str, *, percent: int | None = None, enabled: bool | None = None) -> dict:
    code = clean_code(code)
    with transaction() as conn:
        row = conn.execute(
            "SELECT percent, enabled FROM reseller_codes WHERE reseller_id = ? AND code = ?",
            (reseller_id, code),
        ).fetchone()
        if row is None:
            raise ResellerError("not_found", "No such code")
        new_percent = row["percent"] if percent is None else clean_percent(percent)
        new_enabled = bool(row["enabled"]) if enabled is None else bool(enabled)
        conn.execute(
            "UPDATE reseller_codes SET percent = ?, enabled = ? WHERE reseller_id = ? AND code = ?",
            (new_percent, 1 if new_enabled else 0, reseller_id, code),
        )
    return next(c for c in list_codes(reseller_id) if c["code"] == code)


def delete_code(reseller_id: int, code: str) -> None:
    code = clean_code(code)
    with transaction() as conn:
        done = conn.execute(
            "DELETE FROM reseller_codes WHERE reseller_id = ? AND code = ?", (reseller_id, code)
        )
        if done.rowcount != 1:
            raise ResellerError("not_found", "No such code")


# ------------------------------------------------------------------ bot token


async def verify_bot_token(token: str) -> str:
    """Ask Telegram who owns this token (`getMe`, five seconds at most) and
    return the bot's username. The temporary client is always closed."""
    import asyncio

    from aiogram import Bot
    from aiogram.client.session.aiohttp import AiohttpSession

    if not isinstance(token, str) or not re.fullmatch(r"\d{5,12}:[A-Za-z0-9_-]{30,50}", token):
        raise ResellerError("invalid", "That does not look like a BotFather token")
    from backend.bot.config import bot_config

    if token == bot_config.bot_token:
        raise ResellerError("conflict", "That is the main bot's own token")
    bot = Bot(token=token, session=AiohttpSession(timeout=5))
    try:
        me = await asyncio.wait_for(bot.get_me(), timeout=5)
    except Exception as exc:
        raise ResellerError("invalid", "Telegram did not accept that token") from exc
    finally:
        await bot.session.close()
    if not me.username:
        raise ResellerError("invalid", "That bot has no username")
    return me.username
