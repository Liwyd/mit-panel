"""FSM state groups for multi-step bot flows."""

from aiogram.fsm.state import State, StatesGroup


class TopUp(StatesGroup):
    amount_gb = State()
    awaiting_payment = State()
    receipt = State()


class BlackFriday(StatesGroup):
    """Its own group, so the TopUp payment handlers (delayed, consumption) can
    never fire for a Black Friday quote."""

    choosing = State()
    custom_amount = State()
    awaiting_payment = State()
    receipt = State()
    # Where the chosen volume goes, and the new-panel details when it is a new one.
    choosing_target = State()
    new_server = State()
    new_username = State()
    new_password = State()


class RejectReason(StatesGroup):
    reason = State()


class MessageUser(StatesGroup):
    text = State()


class ChangePassword(StatesGroup):
    current_password = State()
    new_password = State()


class Broadcast(StatesGroup):
    collect = State()


class GrantTraffic(StatesGroup):
    username = State()
    amount = State()
    allocation = State()


class WalletTopUp(StatesGroup):
    amount = State()
    receipt = State()


class DebtPayment(StatesGroup):
    receipt = State()


class TogglePaymentMode(StatesGroup):
    username = State()


class GrantWallet(StatesGroup):
    telegram_id = State()
    amount = State()


class SearchUser(StatesGroup):
    query = State()


class DeductWallet(StatesGroup):
    amount = State()


class NewInvoice(StatesGroup):
    target = State()
    kind = State()
    amount = State()
    sold_gb = State()
    source_grant = State()
    description = State()
    due = State()
    panel = State()


class InvoicePayment(StatesGroup):
    receipt = State()


class CreateAdmin(StatesGroup):
    username = State()
    password = State()
    panel = State()
    traffic = State()
    expiry = State()
    telegram_id = State()


class CreateBot(StatesGroup):
    """Collect a BotFather token, a management code and a domain, then ask the
    mit-seller server to install the bot for whichever admin is in the state's
    data."""

    token = State()
    # The code that gates the bot's panel management. The superadmin picks it:
    # it is written into the bot's config, and the bot asks for it word for
    # word when someone opens the panel section.
    secret = State()
    domain = State()
    # Asked only when the reseller's mit-panel refuses the password the panel
    # knows, so the bot would not be able to sign in to their own panel.
    panel_password = State()


class CreateBotPickAdmin(StatesGroup):
    """R2: the same flow, started from an admin that already exists."""

    admin = State()
    # Asked only when the picked admin has no Telegram id on their row. The
    # bot's ADMIN is that id — the panel's own row id means nothing to the
    # mit-seller server, and a bot built with it belongs to nobody.
    telegram_id = State()


class CreatePanel(StatesGroup):
    name = State()
    url = State()
    username = State()
    password = State()


class SetPricePerGb(StatesGroup):
    value = State()


class SetAdminPrice(StatesGroup):
    admin_username = State()
    price = State()


class ClearAdminPrice(StatesGroup):
    admin_username = State()


class MarkObserver(StatesGroup):
    admin_username = State()


class UnmarkObserver(StatesGroup):
    admin_username = State()


class UnlockAdmin(StatesGroup):
    admin_username = State()


class SetCardNumber(StatesGroup):
    value = State()


class SetForceJoinChannel(StatesGroup):
    value = State()


class AddTutorial(StatesGroup):
    title = State()
    content = State()


class ShopBuy(StatesGroup):
    panel = State()
    amount_gb = State()
    referral_code = State()
    username = State()
    password = State()
    receipt = State()


class ShopApprove(StatesGroup):
    reason = State()


class PanelNote(StatesGroup):
    value = State()


class ReferralManage(StatesGroup):
    owner = State()
    code = State()
    bonus = State()
    price = State()


class ReferralDisable(StatesGroup):
    code_id = State()


class DeleteAdmin(StatesGroup):
    username = State()


class PanelHistory(StatesGroup):
    username = State()


class MaintenancePrice(StatesGroup):
    value = State()


class GrantReseller(StatesGroup):
    """«🤝 دادن نمایندگی»: pick the admin, the panels, then (optionally) the bot token."""

    pick_admin = State()
    pick_panels = State()
    ask_bot = State()
    token = State()


class ResellerManage(StatesGroup):
    """«👥 نماینده‌ها»: the inline screens that edit one reseller."""

    panels = State()
    token = State()
