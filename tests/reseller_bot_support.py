"""A reseller bot driven end to end without ever touching Telegram.

`Harness` builds the real dispatcher (`factory.build_dispatcher`) around a real
`aiogram.Bot` whose HTTP session is `MockedSession`: every API call is recorded
and answered with a canned result, so a test sends updates in and reads the
messages the bot would have sent out.
"""

from __future__ import annotations

import time
from datetime import datetime

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import AnswerCallbackQuery, EditMessageReplyMarkup, EditMessageText, SendMessage, SendPhoto
from aiogram.types import Chat, Message, User

from backend.bot.reseller_bots.factory import build_dispatcher

TOKEN = "123456789:ABCdefGHIjklMNOpqrSTUvwxYZ_0123456789"


class MockedSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls: list = []
        self.fail: dict[type, Exception] = {}
        self._ids = 1000

    async def close(self) -> None:
        pass

    async def stream_content(self, *args, **kwargs):  # pragma: no cover - never downloaded
        yield b""

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        error = self.fail.get(type(method))
        if error is not None:
            raise error
        returning = method.__returning__
        if returning is bool:
            return True
        if returning is User:
            return User(id=42, is_bot=True, first_name="Bot", username="rbot")
        self._ids += 1
        chat_id = getattr(method, "chat_id", None)
        return Message(
            message_id=self._ids, date=datetime.now(),
            chat=Chat(id=chat_id if isinstance(chat_id, int) else 1, type="private"), text="ok",
        )


class Harness:
    def __init__(self, reseller_id: int):
        self.session = MockedSession()
        self.bot = Bot(TOKEN, session=self.session)
        self.dp = build_dispatcher(reseller_id)
        self._update = 0

    # ---------------------------------------------------------------- in

    @staticmethod
    def _user(user_id: int) -> dict:
        return {"id": user_id, "is_bot": False, "first_name": "Person", "username": f"u{user_id}"}

    def _message(self, user_id: int, **fields) -> dict:
        return {
            "message_id": 7, "date": int(time.time()), "chat": {"id": user_id, "type": "private"},
            "from": self._user(user_id), **fields,
        }

    async def send(self, user_id: int, text: str):
        self._update += 1
        message = self._message(user_id, text=text)
        if text.startswith("/"):
            message["entities"] = [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]
        return await self.dp.feed_raw_update(self.bot, {"update_id": self._update, "message": message})

    async def photo(self, user_id: int, file_id: str = "FILE1"):
        self._update += 1
        message = self._message(
            user_id, photo=[{"file_id": file_id, "file_unique_id": f"u-{file_id}", "width": 10, "height": 10}]
        )
        return await self.dp.feed_raw_update(self.bot, {"update_id": self._update, "message": message})

    async def tap(self, user_id: int, data: str):
        self._update += 1
        update = {
            "update_id": self._update,
            "callback_query": {
                "id": f"cb{self._update}", "from": self._user(user_id), "chat_instance": "x", "data": data,
                "message": {
                    "message_id": 9, "date": int(time.time()), "chat": {"id": user_id, "type": "private"},
                    "from": {"id": 42, "is_bot": True, "first_name": "Bot"}, "text": "menu",
                },
            },
        }
        return await self.dp.feed_raw_update(self.bot, update)

    # ---------------------------------------------------------------- out

    def clear(self) -> None:
        self.session.calls.clear()

    def sent(self, chat_id: int | None = None) -> list:
        """Messages and photos the bot sent (to `chat_id`, when given)."""
        out = [c for c in self.session.calls if isinstance(c, (SendMessage, SendPhoto))]
        return [c for c in out if chat_id is None or c.chat_id == chat_id]

    def said(self, chat_id: int | None = None) -> list[str]:
        return [(getattr(c, "text", None) or getattr(c, "caption", None) or "") for c in self.sent(chat_id)]

    def alerts(self) -> list[tuple[str, bool]]:
        return [(c.text or "", bool(c.show_alert)) for c in self.session.calls if isinstance(c, AnswerCallbackQuery)]

    def edits(self) -> list:
        return [c for c in self.session.calls if isinstance(c, (EditMessageText, EditMessageReplyMarkup))]

    def buttons(self, chat_id: int | None = None) -> list[tuple[str, str | None]]:
        """(label, callback_data) of every inline button in the sent messages."""
        out = []
        for call in self.sent(chat_id) + self.edits():
            markup = getattr(call, "reply_markup", None)
            for row in getattr(markup, "inline_keyboard", None) or []:
                out.extend((b.text, b.callback_data) for b in row)
        return out

    def url_buttons(self, chat_id: int | None = None) -> list[tuple[str, str]]:
        """(label, url) of every link button in the sent messages."""
        out = []
        for call in self.sent(chat_id):
            for row in getattr(getattr(call, "reply_markup", None), "inline_keyboard", None) or []:
                out.extend((b.text, b.url) for b in row if b.url)
        return out

    def last_reply_labels(self, chat_id: int) -> list[str]:
        """The labels of the reply keyboard on the latest message sent there."""
        for call in reversed(self.sent(chat_id)):
            markup = getattr(call, "reply_markup", None)
            keyboard = getattr(markup, "keyboard", None)
            if keyboard:
                return [button.text for row in keyboard for button in row]
        return []
