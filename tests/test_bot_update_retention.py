"""The bot startup must preserve Telegram updates queued during a restart."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import aiogram

from backend.bot import content, db, routers, service


def test_bot_startup_does_not_drop_pending_updates(monkeypatch):
    delete_webhook_calls: list[dict[str, bool]] = []

    class FakeBot:
        def __init__(self, *args, **kwargs):
            self.session = self

        async def delete_webhook(self, **kwargs):
            delete_webhook_calls.append(kwargs)

        async def close(self):
            pass

    class FakeDispatcher:
        def __init__(self, *args, **kwargs):
            self.message = SimpleNamespace(outer_middleware=lambda middleware: None)
            self.callback_query = SimpleNamespace(
                outer_middleware=lambda middleware: None
            )

        async def start_polling(self, bot):
            return None

    monkeypatch.setattr(aiogram, "Bot", FakeBot)
    monkeypatch.setattr(aiogram, "Dispatcher", FakeDispatcher)
    monkeypatch.setattr(service, "bot_config", SimpleNamespace(bot_token="test-token"))
    monkeypatch.setattr(db, "init_db", lambda: None)
    monkeypatch.setattr(content, "apply_text_overrides", lambda: None)
    monkeypatch.setattr(routers, "all_routers", [])

    asyncio.run(service._run_bot())

    assert delete_webhook_calls == [{"drop_pending_updates": False}]
