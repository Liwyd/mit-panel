import asyncio
import html
import json
import re
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.config import config
from backend.auth import auth_router
from backend.api import roter_list
from backend.bot import reseller


app = FastAPI(
    title="MIT Panel",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
# The frontend bundle (~1 MB) and the user lists were sent uncompressed; gzip
# shrinks both to roughly a third. Small responses aren't worth compressing.
app.add_middleware(GZipMiddleware, minimum_size=1024)


# A reseller's members use https://host/r/<slug>/..., never the panel's own URL
# path. Every such request is answered by the ordinary routes: this middleware
# (pure ASGI, so it costs nothing on any other request) moves it onto them and
# leaves the slug in `request.state` for the code that must treat it
# differently (the login, the access rules, the branding, index.html).
_RESELLER_PATH_RE = re.compile(r"/r/([a-z0-9-]{3,32})(/.*)?")
_MAIN_PREFIX = f"/{config.URLPATH}"


class _ResellerPathMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        match = _RESELLER_PATH_RE.fullmatch(scope.get("path") or "")
        if match is None:
            await self.app(scope, receive, send)
            return
        slug = match.group(1)
        # A tiny cached sqlite read, run inline on purpose. An unknown or
        # revoked slug is exactly what any other unknown path answers.
        if not reseller.slug_is_active(slug):
            await JSONResponse({"detail": "Not Found"}, status_code=404)(scope, receive, send)
            return

        prefix = f"/r/{slug}"
        new_path = _MAIN_PREFIX + (match.group(2) or "/")
        rewritten = dict(scope)
        rewritten["path"] = new_path
        raw_path = scope.get("raw_path")
        if raw_path is not None:
            if raw_path.startswith(prefix.encode("ascii")):
                rewritten["raw_path"] = _MAIN_PREFIX.encode("utf-8") + (raw_path[len(prefix):] or b"/")
            else:
                rewritten["raw_path"] = new_path.encode("utf-8")
        state = dict(scope.get("state") or {})
        state["reseller_slug"] = slug
        rewritten["state"] = state

        async def send_own(message: Message) -> None:
            # A redirect (Starlette's slash fix-up) must not send the browser
            # to the panel's own path.
            if message["type"] == "http.response.start" and message.get("headers"):
                message = {**message, "headers": [
                    (name, _own_location(value, prefix) if name.lower() == b"location" else value)
                    for name, value in message["headers"]
                ]}
            await send(message)

        await self.app(rewritten, receive, send_own)


def _own_location(value: bytes, prefix: str) -> bytes:
    parts = urlsplit(value.decode("latin-1"))
    if parts.path == _MAIN_PREFIX or parts.path.startswith(_MAIN_PREFIX + "/"):
        parts = parts._replace(path=prefix + parts.path[len(_MAIN_PREFIX):])
    return urlunsplit(parts).encode("latin-1")


app.add_middleware(_ResellerPathMiddleware)


for router in roter_list:
    app.include_router(router, prefix=f"/{config.URLPATH}")
app.include_router(auth_router, prefix=f"/{config.URLPATH}")


class _HashedAssets(StaticFiles):
    """Vite puts a content hash in every file name under /assets, so a name
    never changes meaning: browsers may keep them for good and skip asking."""

    async def get_response(self, path: str, scope: Scope):
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


# index.html names the current hashed bundle, so it must be re-checked on every
# visit or a browser would keep loading the previous release after a deploy.
_NO_CACHE = {"Cache-Control": "no-cache"}

# Serve frontend
frontend_build_path = Path(__file__).parent.parent / "frontend" / "dist"
app.mount(
    f"/{config.URLPATH}/assets",
    _HashedAssets(directory=frontend_build_path / "assets"),
    name="static",
)
index_html_path = frontend_build_path / "index.html"

# Vite copies frontend/public/* (favicon, PWA icons, manifest) to the root of
# the build, and index.html links them as /{URLPATH}/<name>. Only /assets is
# mounted above, so without this they fell through to the SPA catch-all and
# came back as index.html. The allowlist is fixed at startup from the files
# actually in the build root: a request can only ever name one of those
# files, never a path, so there is nothing to traverse.
_PUBLIC_MEDIA_TYPES = {".webmanifest": "application/manifest+json"}


def _public_root_files(build_path: Path) -> dict[str, Path]:
    if not build_path.is_dir():
        return {}
    return {
        p.name: p
        for p in build_path.iterdir()
        if p.is_file() and p.name != "index.html"
    }


_public_files = _public_root_files(frontend_build_path)


# index.html as served: the real file with the address the app lives at told to
# the page before any script runs (`window.__APP_BASE__`), and, on a reseller's
# /r/<slug>/ address, with the panel's own URL path and look taken out. Kept per
# (reseller, branding) for as long as the file on disk is the same one.
_rendered_index: dict[tuple, str] = {}
_rendered_stamp: tuple | None = None
_RENDERED_MAX = 256

_HEAD_OPEN_RE = re.compile(r"<head(?:\s[^>]*)?>", re.IGNORECASE)
_HTML_OPEN_RE = re.compile(r"<html(?:\s[^>]*)?>", re.IGNORECASE)
_TITLE_RE = re.compile(r"<title>.*?</title>", re.IGNORECASE | re.DOTALL)
_ICON_RE = re.compile(r'<link rel="(icon|apple-touch-icon)"[^>]*>')
_APP_TITLE_RE = re.compile(r'(<meta name="apple-mobile-web-app-title" content=")[^"]*(")')
_THEME_CLASSES = {name: f"theme-{name}" for name in reseller.THEMES}


def _script_json(value) -> str:
    """JSON that is safe inside an inline <script>: nothing in it can close the
    tag or open a comment, whatever a reseller named their brand."""
    return (
        json.dumps(value, ensure_ascii=True, separators=(",", ":"))
        .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    )


def _brand_html(text: str, base: str, brand: dict) -> str:
    """The reseller's look in the first bytes of the page: theme class, title,
    app title and icons, so nothing of MIT's shows before the app starts."""
    name = html.escape(str(brand.get("brand_name") or ""), quote=True)
    theme = _THEME_CLASSES.get(brand.get("theme"), _THEME_CLASSES["purple"])

    def with_theme(match: re.Match) -> str:
        tag = match.group(0)
        if re.search(r'\sclass="', tag):
            return re.sub(r'(\sclass=")', rf"\1{theme} ", tag, count=1)
        return f'{tag[:-1]} class="{theme}">'

    text = _HTML_OPEN_RE.sub(with_theme, text, count=1)
    text = _TITLE_RE.sub(lambda _: f"<title>{name}</title>", text, count=1)
    text = _APP_TITLE_RE.sub(lambda m: f"{m.group(1)}{name}{m.group(2)}", text, count=1)
    logo = brand.get("logo_url") if brand.get("has_logo") else None
    if logo:
        href = html.escape(f"{base}{logo}", quote=True)
        text = _ICON_RE.sub(lambda m: f'<link rel="{m.group(1)}" href="{href}">', text)
    return text


def _render_index(slug: str | None, brand: dict | None) -> str | None:
    """The page for the main address (`slug` None) or for /r/<slug>/."""
    global _rendered_stamp
    try:
        stamp = (str(index_html_path), index_html_path.stat().st_mtime_ns)
    except OSError:
        return None
    if stamp != _rendered_stamp:
        _rendered_index.clear()
        _rendered_stamp = stamp
    key = (slug, _script_json(brand) if brand is not None else "")
    page = _rendered_index.get(key)
    if page is None:
        text = index_html_path.read_text(encoding="utf-8")
        if slug is None:
            base = _MAIN_PREFIX
        else:
            base = f"/r/{slug}"
            text = text.replace(f'"{_MAIN_PREFIX}/', f'"{base}/')
            if brand is not None:
                text = _brand_html(text, base, brand)
        scripts = f"<script>window.__APP_BASE__={_script_json(base)}</script>"
        if brand is not None:
            scripts += f"<script>window.__BRAND__={_script_json(brand)}</script>"
        head = _HEAD_OPEN_RE.search(text)
        page = text[: head.end()] + scripts + text[head.end():] if head else scripts + text
        if len(_rendered_index) >= _RENDERED_MAX:
            _rendered_index.clear()
        _rendered_index[key] = page
    return page


def _uses_main_brand(slug: str) -> bool:
    # A disabled brand retains its old address. Revoked addresses still 404.
    row = reseller.get_by_slug(slug)
    return bool(row and not row.get("branding_enabled", 1))


def _not_found() -> JSONResponse:
    return JSONResponse({"detail": "Not Found"}, status_code=404)


@app.get(f"/{config.URLPATH}")
@app.get(f"/{config.URLPATH}/{{path_name:path}}")
async def serve_frontend(request: Request, path_name: str = ""):
    slug = getattr(request.state, "reseller_slug", None)
    public_file = _public_files.get(path_name)
    if public_file is not None and public_file.is_file():
        if slug is not None and public_file.suffix == ".webmanifest":
            # An installed app is named after the reseller, not after MIT.
            brand = await run_in_threadpool(reseller.branding_for_slug, slug)
            if brand is None:
                if await run_in_threadpool(_uses_main_brand, slug):
                    return FileResponse(public_file, media_type=_PUBLIC_MEDIA_TYPES[".webmanifest"])
                return _not_found()
            try:
                manifest = json.loads(public_file.read_text(encoding="utf-8"))
                manifest["name"] = manifest["short_name"] = brand["brand_name"]
                return Response(
                    json.dumps(manifest, ensure_ascii=False),
                    media_type=_PUBLIC_MEDIA_TYPES[".webmanifest"],
                )
            except (OSError, ValueError, TypeError):
                pass  # an unreadable manifest is served as it is, below
        return FileResponse(
            public_file,
            media_type=_PUBLIC_MEDIA_TYPES.get(public_file.suffix),
        )
    if index_html_path.exists():
        brand = None
        if slug is not None:
            brand = await run_in_threadpool(reseller.branding_for_slug, slug)
            if brand is None and not await run_in_threadpool(_uses_main_brand, slug):
                return _not_found()
        page = _render_index(slug, brand)
        if page is not None:
            return HTMLResponse(page, headers=_NO_CACHE)
    return {"error": "Frontend build not found"}


@app.on_event("startup")
async def _start_background_tasks():
    # Create/refresh the bot-owned tables (analytics included) even when no
    # Telegram bot is configured: the analytics page needs its tables on a
    # bot-less install too. Idempotent DDL, and synchronous on this thread, so
    # the bot's own later init_db() runs after it rather than beside it.
    #
    # Guarded: a failure here must degrade the analytics page, never refuse to
    # boot a panel that is already serving people.
    from backend.bot import db as bot_db
    from backend.utils.logger import logger

    try:
        bot_db.init_db()
    except Exception:
        logger.exception("init_db failed at startup; some tables may be missing")

    # Periodic Telegram backup (configurable from Settings)
    from backend.services.backup_scheduler import backup_scheduler

    asyncio.create_task(backup_scheduler())

    # Read-only recorder feeding the Analytics usage charts (never charges).
    # Supervised like every other background loop, so a crash restarts it.
    from backend.bot.service import _supervised
    from backend.services.marzban.usage_recorder import run_usage_recorder

    asyncio.create_task(_supervised("usage_recorder", run_usage_recorder))

    # Infrastructure monitoring: rollups + retention, and the fleet checks
    # (offline agents, certificates, Marzban nodes, alert delivery).
    from backend.services.monitoring.runner import run_fleet_loop, run_rollup_loop
    from backend.services.monitoring.renewals import run_estimate_loop, run_loop as run_renewals_loop

    asyncio.create_task(_supervised("monitoring_rollup", run_rollup_loop))
    asyncio.create_task(_supervised("monitoring_fleet", run_fleet_loop))
    asyncio.create_task(_supervised("server_renewals", run_renewals_loop))
    asyncio.create_task(_supervised("server_renewal_estimates", run_estimate_loop))

    # Start top-up bot if BOT_TOKEN is configured
    from backend.bot.service import start_bot

    start_bot()
