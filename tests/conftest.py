"""Test bootstrap.

`backend.config.env` validates its settings the moment it is imported and
every backend package pulls it in transitively, so the required keys are
placed in the environment before any `backend` module is loaded.  Real values
are never read: environment variables outrank the project's `.env` file.
"""

import os

os.environ.setdefault("ADMIN_USERNAME", "test-superadmin")
os.environ.setdefault("ADMIN_PASSWORD", "test-password")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret")
os.environ.setdefault("BOT_API_KEY", "test-bot-key")

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.bot.db as bot_db
import backend.bot.panel_client as panel_client_module
import backend.bot.access_lock as access_lock_module
import backend.bot.approvals as approvals_module
import backend.bot.routers.bot_provision as bot_provision_module
import backend.bot.usage_sync as usage_sync_module
import backend.db.engin as engin_module
from backend.db import crud
from backend.db.engin import Base
from backend.db.model import Panels


@pytest.fixture()
def db_session():
    """The session every test writes through — an in-memory database."""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture(autouse=True)
def _isolate_from_live_database(db_session, monkeypatch):
    """Redirect every module that opens the database on its own.

    `backend.db.engin` hardcodes `data/mitpanel.db`, the file this application
    serves production traffic from.  Patching the module globals here (rather
    than trusting each test to remember) means a test can never reach it.
    """
    factory = sessionmaker(bind=db_session.get_bind(), autoflush=False)
    monkeypatch.setattr(engin_module, "sessionLocal", factory)
    monkeypatch.setattr(panel_client_module, "sessionLocal", factory)
    monkeypatch.setattr(access_lock_module, "sessionLocal", factory)
    monkeypatch.setattr(approvals_module, "sessionLocal", factory)
    # These modules imported the name rather than reading it through the
    # module, so patching `engin` alone leaves them on the live file.
    monkeypatch.setattr(usage_sync_module, "sessionLocal", factory)
    monkeypatch.setattr(bot_provision_module, "sessionLocal", factory)
    yield


@pytest.fixture()
def ledger(tmp_path, monkeypatch):
    """`backend.bot.db` with its SQLite file pointed at a temp directory.

    That module opens its own connection at a path derived from the live
    installation, so without this a bot test would write into the panel's real
    data volume."""
    monkeypatch.setattr(
        bot_db, "bot_config", SimpleNamespace(sqlite_path=str(tmp_path / "bot.db"))
    )
    bot_db.init_db()
    return bot_db


@pytest.fixture()
def marzban_panel(db_session) -> Panels:
    """A Marzban panel row the provisioning paths look up by name."""
    db_session.add(
        Panels(
            panel_type="marzban",
            name="panel-one",
            url="http://marzban.test:8000",
            username="sudo",
            password="sudo-pass",
        )
    )
    db_session.commit()
    return db_session.query(Panels).filter_by(name="panel-one").one()


@pytest.fixture()
def panel_client():
    """`backend.bot.panel_client` with the session redirected (done in the
    autouse fixture, re-exported here so tests can name what they use)."""
    return panel_client_module


@pytest.fixture()
def admin_row(db_session):
    def _get(username: str):
        db_session.expire_all()
        return crud.get_admin_by_username(db_session, username)

    return _get


# --- infrastructure monitoring ----------------------------------------------

from datetime import datetime, timedelta, timezone  # noqa: E402


class MonClock:
    """The clock monitoring reads (`monitoring.store.now`), held still."""

    def __init__(self, start: datetime):
        self.t = start

    def __call__(self) -> datetime:
        return self.t

    def advance(self, **delta) -> datetime:
        self.t = self.t + timedelta(**delta)
        return self.t


@pytest.fixture()
def clock(monkeypatch):
    from backend.services.monitoring import store

    held = MonClock(datetime(2026, 12, 12, 8, 0, 0, tzinfo=timezone.utc))
    monkeypatch.setattr(store, "now", held)
    return held


@pytest.fixture()
def mon(ledger, clock, monkeypatch, tmp_path):
    """Monitoring against a temp database file and temp settings, with the
    clock held, the 2 s heartbeat rate limit off and nothing queued to send."""
    from backend.services.monitoring import alerts, ingest, nodes, notify
    from backend.utils import settings_store

    monkeypatch.setattr(settings_store, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    monkeypatch.setattr(settings_store, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(settings_store, "_settings_cache", None)
    monkeypatch.setattr(settings_store, "_settings_cache_time", 0)
    monkeypatch.setattr(ingest, "MIN_BEAT_GAP_S", 0)
    monkeypatch.setattr(alerts, "_started_at", -10_000.0)
    monkeypatch.setattr(nodes, "_last_poll", None)
    ingest._last_accept.clear()
    alerts._last_growth.clear()
    notify.outbox.clear()
    yield ledger
    notify.outbox.clear()
    ingest._last_accept.clear()


@pytest.fixture()
def server(db_session):
    return crud.add_server(db_session, "web-1")


@pytest.fixture()
def api(mon):
    """A client that is the superadmin; `api.base` is the monitoring prefix."""
    from fastapi.testclient import TestClient

    from backend.app import app
    from backend.auth.auth import get_current_admin
    from backend.config import config

    app.dependency_overrides[get_current_admin] = lambda: {"role": "superadmin", "username": "root"}
    client = TestClient(app, raise_server_exceptions=False)
    client.base = f"/{config.URLPATH}/superadmin/monitoring"
    client.root = f"/{config.URLPATH}"
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_current_admin, None)
