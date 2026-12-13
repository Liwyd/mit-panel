from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel


class ResponseModel(BaseModel):
    success: bool
    message: str
    data: Optional[Any] = None


class AdminOutput(BaseModel):
    id: int
    username: str
    is_active: bool
    panel: str
    inbound_id: Optional[str]
    marzban_inbounds: Optional[str] = None
    marzban_all_inbounds: bool = False
    traffic: float
    initial_traffic: float = 0
    update_return_traffic: bool
    delete_return_traffic: bool
    expiry_date: Optional[datetime]
    telegram_id: Optional[int] = None
    # Why the bot locked this admin's login; None for everyone else. Shown as
    # a badge on the Admins page (see backend/bot/access_lock.py).
    suspended_reason: Optional[str] = None
    # «ادمین ویژه»: billed for real usage (backend/bot/metering.py). Filled
    # in by the superadmin admin list; False everywhere else.
    metered: bool = False

    class Config:
        from_attributes = True


class AdminCredentialsOutput(BaseModel):
    """Deliberately minimal — separate from AdminOutput so the Marzban password
    never leaks into any response except this one dedicated bulk-export call."""

    username: str
    telegram_id: Optional[int] = None
    marzban_password: Optional[str] = None

    class Config:
        from_attributes = True


class PanelOutput(BaseModel):
    id: int
    panel_type: str
    name: str
    url: str
    is_active: bool

    class Config:
        from_attributes = True


class ServerOutput(BaseModel):
    id: int
    name: str
    status: str
    last_seen_at: Optional[datetime] = None
    cpu_percent: Optional[float] = None
    cpu_cores: Optional[int] = None
    ram_used: Optional[int] = None
    ram_total: Optional[int] = None
    swap_used: Optional[int] = None
    swap_total: Optional[int] = None
    disk_used: Optional[int] = None
    disk_total: Optional[int] = None


class ServerCreatedOutput(BaseModel):
    id: int
    name: str
    token: str


class ClientsOutput(BaseModel):
    id: int | str = 0
    uuid: str = 0
    username: str
    email: Optional[str] = None
    status: bool = True
    is_online: bool = False
    online_at: Optional[str] = None
    data_limit: int
    used_data: int
    expiry_date: Optional[datetime] = None
    expiry_date_unix: Optional[int]
    sub_id: Optional[str] = None
    flow: Optional[str] = None
    # Marzban «on hold»: enabled, but its validity only starts at the first
    # connection. `status` stays True for such a user (it is not disabled).
    on_hold: bool = False
    on_hold_days: Optional[int] = None

    class Config:
        from_attributes = True


class TelegramBotOutput(BaseModel):
    """Never carries the API keys, only whether they are set."""

    id: int
    name: str
    url: Optional[str] = None
    admin_id: Optional[int] = None
    admin_username: Optional[str] = None
    bot_username: Optional[str] = None
    is_active: bool = True
    created_at: Optional[datetime] = None
