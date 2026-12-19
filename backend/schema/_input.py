import math
import time
from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field, field_validator

from backend.bot.validation import is_valid_username


def _check_new_username(value: str) -> str:
    """A newly created panel's username must pass the MIT Panel login form's
    rule, or the panel can never be logged into."""
    if not is_valid_username(value):
        raise ValueError(
            "Username may only use English letters, digits, underscores, dots and "
            "hyphens, 3-50 characters, starting with a letter or digit"
        )
    return value


class AdminInput(BaseModel):
    username: str
    password: str
    is_active: bool = True
    panel: str
    inbound_id: Optional[str] = None
    flow: Optional[str] = None
    marzban_inbounds: Optional[str] = None
    marzban_password: Optional[str] = None
    marzban_all_inbounds: bool = False
    traffic: float = 0.0
    update_return_traffic: bool = False
    delete_return_traffic: bool = False
    expiry_date: datetime | None
    telegram_id: Optional[int] = None

    @field_validator("username")
    @classmethod
    def _valid_username(cls, value: str) -> str:
        return _check_new_username(value)


class AdminUpdateInput(BaseModel):
    username: str
    password: Optional[str] = None
    is_active: bool
    panel: str
    inbound_id: Optional[str] = None
    flow: Optional[str] = None
    marzban_inbounds: Optional[str] = None
    marzban_password: Optional[str] = None
    marzban_all_inbounds: bool = False
    traffic: float
    initial_traffic: Optional[float] = None
    update_return_traffic: bool = False
    delete_return_traffic: bool = False
    expiry_date: datetime | None
    telegram_id: Optional[int] = None


class PanelInput(BaseModel):
    panel_type: str = "3x-ui"
    name: str
    url: str
    sub_url: str | None = None
    username: Optional[str] = None
    password: Optional[str] = None
    token: Optional[str] = None
    is_active: bool = True


class ClientInput(BaseModel):
    email: str
    id: str  # UUID
    enable: bool = True
    expiry_time: int
    # Required, not defaulted: pydantic does not validate defaults, so a
    # request that omitted `total` used to land here as 0 — which Marzban reads
    # as "no limit", handing out unlimited traffic below the declared floor.
    total: float = Field(ge=104857600, description="Minimum 0.1 GB (100 MB)")
    sub_id: str
    flow: str = ""
    # Marzban only: start the validity at the user's first connection instead
    # of now. The days come from `on_hold_days`, or are derived from
    # `expiry_time` when that is absent. Ignored by every other panel type.
    on_hold: bool = False
    on_hold_days: Optional[int] = Field(None, ge=1, le=3650)

    def on_hold_seconds(self, now: float | None = None) -> int:
        """Validity to start at first connection, in seconds; 0 when the user
        is created the ordinary way (not requested, or no days to count)."""
        if not self.on_hold:
            return 0
        days = self.on_hold_days
        if days is None:
            if not self.expiry_time:
                return 0
            remaining = self.expiry_time / 1000 - (time.time() if now is None else now)
            days = math.ceil(remaining / 86400)
        return days * 86400 if days > 0 else 0


class ClientUpdateInput(BaseModel):
    email: str
    enable: bool = True
    expiry_time: int
    total: float = Field(ge=104857600, description="Minimum 0.1 GB (100 MB)")
    sub_id: str
    flow: str = ""
    # Marzban only, for a user still waiting for its first connection: a new
    # validity length in days. Absent keeps the one it already has.
    on_hold_days: Optional[int] = Field(None, ge=1, le=3650)


class PinInput(BaseModel):
    user_key: str = Field(min_length=1, max_length=200)


class NewsInput(BaseModel):
    news: str = Field(
        max_length=250, description="News content must be 250 characters or less"
    )


class BotTopupInput(BaseModel):
    telegram_id: int
    added_gb: float = Field(gt=0)
    # Which of this person's panels to credit. Optional for backwards
    # compatibility: when omitted, the call targets their only panel.
    username: Optional[str] = None


class BotChangePasswordInput(BaseModel):
    telegram_id: int
    new_password: str = Field(min_length=1)
    current_password: str = Field(min_length=1)
    username: Optional[str] = None


class BotGrantInput(BaseModel):
    """Superadmin granting traffic straight to a panel, by username — no
    Telegram link required, so panels nobody has linked yet can still be topped up."""

    username: str
    added_gb: float = Field(gt=0)


class BotCreateAdminInput(BaseModel):
    """Superadmin provisioning a new reseller panel from the bot."""

    username: str
    password: str = Field(min_length=1, max_length=100)
    panel: str
    traffic_gb: float = Field(ge=0)
    expiry_days: Optional[int] = None
    telegram_id: Optional[int] = None

    @field_validator("username")
    @classmethod
    def _valid_username(cls, value: str) -> str:
        return _check_new_username(value)


class SettingsInput(BaseModel):
    christmas_enabled: Optional[bool] = None
    login_title: Optional[str] = None
    telegram_bot_token: Optional[str] = None
    telegram_chat_id: Optional[str] = None
    backup_enabled: Optional[bool] = None
    backup_interval_hours: Optional[int] = None
    bot_enabled: Optional[bool] = None
    bot_token: Optional[str] = None
    bot_superadmin_ids: Optional[str] = None
    bot_media_dir: Optional[str] = None
    bot_min_gb: Optional[float] = None
    bot_max_gb: Optional[float] = None
    bot_panel_link_url: Optional[str] = None
    agent_base_url: Optional[str] = None
    mitseller_server: Optional[str] = None
    mitseller_provision_token: Optional[str] = None
    mitseller_server_cert: Optional[str] = None
    black_friday_enabled: Optional[bool] = None
    black_friday_ends_at: Optional[str] = None
    cost_per_gb: Optional[float] = Field(default=None, ge=0, le=1_000_000)
    # 0.1-10 on purpose: a typo such as 14 for 1.4 is refused rather than
    # silently cutting every cost on the profit page by ten.
    traffic_multiplier: Optional[float] = Field(default=None, ge=0.1, le=10)
    fixed_monthly_cost: Optional[float] = Field(default=None, ge=0, le=1_000_000_000_000)
    monthly_revenue_target: Optional[float] = Field(default=None, ge=0, le=1_000_000_000_000)
    customer_change_threshold: Optional[float] = Field(default=None, ge=1, le=50)

    @field_validator("black_friday_ends_at")
    @classmethod
    def _valid_end(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        try:
            datetime.fromisoformat(value.strip())
        except ValueError as exc:
            raise ValueError("black_friday_ends_at must be an ISO 8601 date") from exc
        return value.strip()


class ServerInput(BaseModel):
    name: str = Field(min_length=1)


class ServerReorderInput(BaseModel):
    ordered_ids: list[int]


class ServerHeartbeatInput(BaseModel):
    cpu_percent: float = Field(ge=0)
    cpu_cores: int = Field(ge=0)
    ram_used: int = Field(ge=0)
    ram_total: int = Field(ge=0)
    swap_used: int = Field(ge=0)
    swap_total: int = Field(ge=0)
    disk_used: int = Field(ge=0)
    disk_total: int = Field(ge=0)


class TelegramBotInput(BaseModel):
    name: str
    url: str
    owner_key: str
    manager_key: str
    admin_id: Optional[int] = None
    is_active: bool = True


class NodeNamesInput(BaseModel):
    # Node key ("master" or Marzban's node id) -> name; blank restores Marzban's.
    names: dict[str, str] = {}


class BotSuspensionInput(BaseModel):
    telegram_id: int
    username: Optional[str] = None
    # Why the panel is locked; None lifts the lock.
    reason: Optional[str] = None


class TelegramBotUpdateInput(BaseModel):
    """Every field optional; a key left empty keeps the stored one."""

    name: Optional[str] = None
    url: Optional[str] = None
    owner_key: Optional[str] = None
    manager_key: Optional[str] = None
    admin_id: Optional[int] = None
    unassign: bool = False
    is_active: Optional[bool] = None
