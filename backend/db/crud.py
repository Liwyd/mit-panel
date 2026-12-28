from datetime import datetime
from secrets import token_hex
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from backend.db.model import (
    Admins,
    AdminTrafficLog,
    AdminUsageHourly,
    Panels,
    News,
    SanaeiUsers,
    Servers,
    MarzbanUsers,
    TelegramBots,
)
from backend.schema._input import AdminInput, AdminUpdateInput, PanelInput
from backend.auth.hash import hash_password
from backend.utils.logger import logger


def _disable_maintenance(
    db: Session, *, bot_id: int | None = None, admin_id: int | None = None
) -> None:
    # The optional ledger may not exist when the Telegram bot has never run.
    # Use this very ORM transaction so assignment and billing cannot diverge.
    exists = db.execute(text(
        "SELECT 1 FROM sqlite_master "
        "WHERE type = 'table' AND name = 'maintenance_subscriptions'"
    )).first()
    if exists:
        field, value = ("bot_id", bot_id) if bot_id is not None else ("admin_id", admin_id)
        db.execute(
            text(f"UPDATE maintenance_subscriptions SET enabled = 0 WHERE {field} = :value"),
            {"value": value},
        )


def get_all_admins(db: Session):
    return db.query(Admins).all()


def add_admin(db: Session, admin_input: AdminInput) -> None:
    try:
        hashed_pwd = hash_password(password=admin_input.password)
    except Exception as e:
        raise e

    admin = Admins(
        username=admin_input.username,
        hashed_password=hashed_pwd,
        is_active=admin_input.is_active,
        panel=admin_input.panel,
        inbound_id=admin_input.inbound_id,
        inbound_flow=admin_input.flow,
        marzban_inbounds=admin_input.marzban_inbounds,
        marzban_password=admin_input.marzban_password,
        marzban_all_inbounds=admin_input.marzban_all_inbounds,
        traffic=admin_input.traffic,
        initial_traffic=admin_input.traffic,
        update_return_traffic=admin_input.update_return_traffic,
        delete_return_traffic=admin_input.delete_return_traffic,
        expiry_date=admin_input.expiry_date,
        telegram_id=admin_input.telegram_id,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)


def get_admin_by_username(db: Session, username: str):
    return db.query(Admins).filter(Admins.username == username).first()


def admin_username_exists(db: Session, username: str) -> bool:
    """True when any admin already has this username, ignoring case.

    Used before creating a panel, so `Ali` cannot be created next to `ali`.
    Login keeps the exact match in `get_admin_by_username`.
    """
    return (
        db.query(Admins.id)
        .filter(func.lower(Admins.username) == username.lower())
        .first()
        is not None
    )


def get_admin_by_id(db: Session, admin_id: int):
    return db.query(Admins).filter(Admins.id == admin_id).first()


def change_admin_status(db: Session, admin_id: int) -> bool:
    admin = db.query(Admins).filter(Admins.id == admin_id).first()
    if admin:
        admin.is_active = not admin.is_active
        db.commit()
        return True
    return False


def update_admin_values(
    db: Session, admin_id: int, admin_input: AdminUpdateInput
) -> bool:
    admin = db.query(Admins).filter(Admins.id == admin_id).first()
    new_password = (
        hash_password(admin_input.password)
        if admin_input.password
        else admin.hashed_password
    )
    if admin:
        from backend.bot.consumption import enrollment
        from backend.bot.consumption_ledger import BillingDeferred

        tracked = enrollment(db, admin_id, lock=True)
        if tracked and (
            admin_input.panel != admin.panel
            or admin_input.username != admin.username
            or (int(admin_input.traffic) != admin.traffic and int(admin_input.traffic) < tracked["available_bytes"])
        ):
            raise BillingDeferred("This edit conflicts with the reseller's consumption quota")
        if admin.username != admin_input.username or admin.telegram_id != admin_input.telegram_id:
            _disable_maintenance(db, admin_id=admin_id)
        admin.username = admin_input.username
        admin.hashed_password = new_password
        admin.is_active = admin_input.is_active
        admin.panel = admin_input.panel
        admin.inbound_id = admin_input.inbound_id
        admin.inbound_flow = admin_input.flow
        admin.marzban_inbounds = admin_input.marzban_inbounds
        if admin_input.marzban_password is not None:
            admin.marzban_password = admin_input.marzban_password
        admin.marzban_all_inbounds = admin_input.marzban_all_inbounds
        if admin_input.initial_traffic is not None:
            admin.traffic = int(admin_input.traffic)
            admin.initial_traffic = int(admin_input.initial_traffic)
        else:
            traffic_delta = int(admin_input.traffic) - (admin.traffic or 0)
            admin.traffic = int(admin_input.traffic)
            if traffic_delta > 0:
                admin.initial_traffic = (admin.initial_traffic or 0) + traffic_delta
        admin.update_return_traffic = admin_input.update_return_traffic
        admin.delete_return_traffic = admin_input.delete_return_traffic
        admin.expiry_date = admin_input.expiry_date
        admin.telegram_id = admin_input.telegram_id
        db.commit()
        return True
    return False


def _table_exists(db: Session, name: str) -> bool:
    """Whether a bot-owned table is present, in this very transaction.

    The analytics tables are created by backend/bot/db.py init_db() rather
    than alembic (see AGENTS.md), so a deployment whose init_db has not run
    yet must never have a balance change fail over a missing analytics table.
    """
    try:
        return (
            db.execute(
                text(
                    "SELECT 1 FROM sqlite_master "
                    "WHERE type = 'table' AND name = :name"
                ),
                {"name": name},
            ).first()
            is not None
        )
    except Exception:
        # Unknown is treated as absent: analytics may lose a row, billing must
        # never lose a charge.
        return False


def _log_sale(db: Session, admin_id: int | None, amount, kind: str) -> None:
    """Add the sales-log row to the same commit as the balance change.

    Only analytics reads it, so a bad value or a not-yet-created table is
    skipped rather than raised — a charge must not be undone by reporting.
    """
    try:
        amount = int(amount or 0)
    except (TypeError, ValueError):
        return
    if not amount or admin_id is None:
        return
    if not _table_exists(db, "admin_traffic_log"):
        logger.warning(
            "admin_traffic_log is missing; skipping a %s of %s for admin #%s",
            kind,
            amount,
            admin_id,
        )
        return
    db.add(AdminTrafficLog(admin_id=admin_id, amount=amount, kind=kind))


def _lock_and_refresh_traffic(db: Session, admin: Admins) -> int:
    """Take SQLite's writer lock, then read the live balance in this session."""
    connection = db.connection()
    connection.exec_driver_sql(
        "UPDATE admins SET traffic = COALESCE(traffic, 0) WHERE id = ?", (admin.id,)
    )
    db.refresh(admin, attribute_names=["traffic"])
    return int(admin.traffic or 0)


def remove_admin(db: Session, admin_id: int) -> bool:
    admin = db.query(Admins).filter(Admins.id == admin_id).first()
    if admin:
        from backend.bot.consumption_ledger import BillingDeferred

        # A sync CRUD deletion cannot perform the final Marzban read needed to
        # settle metered usage or a metered reseller part. It also must not
        # erase the identity behind an in-flight create or an unpaid grant.
        checks = (
            ("metered_accounts", "SELECT 1 FROM metered_accounts WHERE admin_id = :id AND enabled = 1"),
            # Older releases created a zero part even for ordinary resellers.
            # Only a live meter requires a final reading.
            ("reseller_meter_parts", "SELECT 1 FROM reseller_meter_parts p JOIN metered_accounts m "
             "ON m.admin_id = p.reseller_id AND m.enabled=1 WHERE p.admin_id=:id OR p.reseller_id=:id"),
            ("reseller_reservations", "SELECT 1 FROM reseller_reservations WHERE reseller_id = :id"),
        )
        for table, query in checks:
            if _table_exists(db, table) and db.execute(text(query), {"id": admin_id}).first():
                raise BillingDeferred("Settle metered usage or pending reseller creation before deleting this admin")
        is_reseller = _table_exists(db, "resellers") and db.execute(
            text("SELECT 1 FROM resellers WHERE admin_id = :id"), {"id": admin_id}
        ).first()
        is_member = _table_exists(db, "reseller_members") and db.execute(
            text("SELECT 1 FROM reseller_members WHERE admin_id = :id"), {"id": admin_id}
        ).first()
        if is_reseller or is_member:
            if _table_exists(db, "reseller_grants") and db.execute(
                text("SELECT 1 FROM reseller_grants WHERE reseller_id = :id AND invoice_id IS NULL LIMIT 1"),
                {"id": admin_id},
            ).first():
                raise BillingDeferred("Invoice this reseller's pending grants before deleting the account")
            if _table_exists(db, "invoices") and db.execute(
                text("SELECT 1 FROM invoices WHERE admin_username = :username AND status = 'pending' LIMIT 1"),
                {"username": admin.username},
            ).first():
                raise BillingDeferred("Settle this reseller's pending invoices before deleting the account")
            if _table_exists(db, "debts") and db.execute(
                text("SELECT 1 FROM debts WHERE username = :username AND amount > 0 LIMIT 1"),
                {"username": admin.username},
            ).first():
                raise BillingDeferred("Settle this reseller's outstanding debt before deleting the account")
        from backend.bot.consumption import remove_closed_account

        remove_closed_account(db, admin_id)
        _disable_maintenance(db, admin_id=admin_id)
        # Analytics rows follow the admin, so a later audit of the log can't
        # turn up ids that belong to nobody.
        if _table_exists(db, "admin_traffic_log"):
            db.query(AdminTrafficLog).filter(AdminTrafficLog.admin_id == admin_id).delete(
                synchronize_session=False
            )
        if _table_exists(db, "admin_usage_hourly"):
            db.query(AdminUsageHourly).filter(AdminUsageHourly.admin_id == admin_id).delete(
                synchronize_session=False
            )
        # A deleted admin leaves any reseller tier they were in: as a member
        # they are detached, as a reseller they are revoked (their members go
        # back to the superadmin; grants and invoices stay). Nothing happens
        # unless those tables hold a row for this id.
        if _table_exists(db, "reseller_members"):
            # A reseller who is themselves a member of another one (a nested
            # reseller) hands their own members to the reseller above instead of
            # dropping them back to the superadmin; a level-1 one, with no
            # parent, keeps today's behaviour. Holds they placed move with the
            # members, so nobody is ever left with a hold no one can lift.
            parent_id = None
            if _table_exists(db, "resellers"):
                above = db.execute(text(
                    "SELECT m.reseller_id AS parent_id FROM reseller_members m "
                    "JOIN resellers r ON r.admin_id = m.reseller_id AND r.status = 'active' "
                    "WHERE m.admin_id = :id"
                ), {"id": admin_id}).mappings().first()
                parent_id = above["parent_id"] if above else None
            if parent_id is not None:
                db.execute(text(
                    "UPDATE reseller_members SET reseller_id = :parent WHERE reseller_id = :id"
                ), {"id": admin_id, "parent": parent_id})
                if _table_exists(db, "reseller_holds"):
                    db.execute(text(
                        "UPDATE reseller_holds SET by_reseller_id = :parent WHERE by_reseller_id = :id"
                    ), {"id": admin_id, "parent": parent_id})
                db.execute(text("DELETE FROM reseller_members WHERE admin_id = :id"), {"id": admin_id})
            elif _table_exists(db, "admin_locks"):
                # Legacy root locks were direct-member only. With hold records,
                # also release descendants held by this root while preserving a
                # nested reseller's own holds on their surviving subtree.
                hold_scope = (
                    " OR EXISTS (SELECT 1 FROM reseller_holds h WHERE h.admin_id = a.id "
                    "AND h.kind = 'lock' AND h.by_reseller_id = :id)"
                    if _table_exists(db, "reseller_holds") else ""
                )
                held = (
                    "SELECT a.username FROM admins a JOIN admin_locks l "
                    "ON l.admin_username = a.username AND l.reason = 'reseller' "
                    "WHERE (a.id IN (SELECT admin_id FROM reseller_members WHERE reseller_id = :id)"
                    f"{hold_scope})"
                )
                db.execute(text(
                    "UPDATE admins SET suspended_reason = NULL, hashed_password = "
                    "(SELECT l.original_hashed_password FROM admin_locks l "
                    "WHERE l.admin_username = admins.username) "
                    f"WHERE username IN ({held})"
                ), {"id": admin_id})
                db.execute(text(f"DELETE FROM admin_locks WHERE admin_username IN ({held})"), {"id": admin_id})
            if _table_exists(db, "bot_requests"):
                columns = {row[1] for row in db.execute(text("PRAGMA table_info(bot_requests)")).all()}
                if {"stage", "reseller_id"} <= columns:
                    if parent_id is None:
                        db.execute(text(
                            "UPDATE bot_requests SET stage = 'superadmin', reseller_id = NULL "
                            "WHERE stage = 'reseller' AND status = 'pending' AND reseller_id = :id"
                        ), {"id": admin_id})
                    else:
                        db.execute(text(
                            "UPDATE bot_requests SET reseller_id = :parent "
                            "WHERE stage = 'reseller' AND status = 'pending' AND reseller_id = :id"
                        ), {"id": admin_id, "parent": parent_id})
            if _table_exists(db, "reseller_holds"):
                # Rows about the departed admin itself go with it, and so do
                # holds only they could have lifted (their own members have just
                # left the tier); a re-parented member's hold moved up above.
                db.execute(text("DELETE FROM reseller_holds WHERE admin_id = :id"), {"id": admin_id})
                if parent_id is None:
                    db.execute(text("DELETE FROM reseller_holds WHERE by_reseller_id = :id"), {"id": admin_id})
            db.execute(text("DELETE FROM reseller_members WHERE admin_id = :id OR reseller_id = :id"), {"id": admin_id})
            db.execute(text("DELETE FROM reseller_meter_parts WHERE admin_id = :id OR reseller_id = :id"), {"id": admin_id})
        if _table_exists(db, "resellers"):
            db.execute(
                text("UPDATE resellers SET status = 'revoked', bot_enabled = 0 WHERE admin_id = :id"),
                {"id": admin_id},
            )
        # SQLite doesn't enforce the FK's ON DELETE here; unassign by hand so
        # the bot stays (superadmin-only) instead of pointing at a dead id.
        db.query(TelegramBots).filter(TelegramBots.admin_id == admin_id).update({TelegramBots.admin_id: None})
        db.delete(admin)
        db.commit()
        return True
    return False


def reduce_admin_traffic(db: Session, admin: Admins, used_traffic) -> None:
    # Acquire SQLite's write lock before refreshing. A stale ORM object must not
    # erase a concurrent reseller grant or debit, and the sale log must use the
    # actual balance that gave up quota.
    amount = max(int(used_traffic or 0), 0)
    before = max(_lock_and_refresh_traffic(db, admin), 0)
    admin.traffic = max(before - amount, 0)
    _log_sale(db, admin.id, before - admin.traffic, "charge")
    db.commit()


def reduce_admin_traffic_debt(db: Session, admin: Admins, amount: int) -> None:
    """Deduct quota without the zero floor that normal accounting uses.

    This is only for the usage sync charging users created outside the bot.
    Those can exceed everything the reseller ever bought, and clamping at
    zero would erase the evidence: `traffic` is allowed to go negative so
    the panel stops selling configs that have not been paid for, and the
    size of the debt is what the invoice asks for.
    """
    amount = max(int(amount), 0)
    admin.traffic = _lock_and_refresh_traffic(db, admin) - amount
    # Debt charges are sales too: a real user exists on the panel because of
    # them, and the analytics page's daily rate would understate the week
    # without them.
    _log_sale(db, admin.id, amount, "charge")
    db.commit()


def increase_admin_traffic(db: Session, admin: Admins, added_traffic) -> None:
    amount = int(added_traffic)
    admin.traffic = _lock_and_refresh_traffic(db, admin) + amount
    _log_sale(db, admin.id, -amount, "refund")
    db.commit()


def get_admin_by_telegram_id(db: Session, telegram_id: int):
    return db.query(Admins).filter(Admins.telegram_id == telegram_id).first()


def get_admins_by_telegram_id(db: Session, telegram_id: int) -> list[Admins]:
    """Every admin (panel) owned by this Telegram account — one person can own several."""
    return db.query(Admins).filter(Admins.telegram_id == telegram_id).all()


def get_owned_admin(db: Session, telegram_id: int, username: str):
    """One specific panel, but only if this Telegram account actually owns it.

    Matching on both columns is what stops a caller from naming someone else's
    panel and having it charged or re-passworded.
    """
    return (
        db.query(Admins)
        .filter(Admins.telegram_id == telegram_id, Admins.username == username)
        .first()
    )


def grant_admin_traffic(db: Session, admin: Admins, added_traffic) -> None:
    """Grant NEW quota to an admin (e.g. a paid top-up via the bot).

    Unlike increase_admin_traffic (used by limit_handler.py to refund traffic a
    user already had but didn't use — where initial_traffic must NOT move), this
    also raises initial_traffic, since the admin's total granted quota actually
    went up and the panel's Remaining/Initial display should reflect that.
    """
    db.query(Admins).filter(Admins.id == admin.id).update(
        {
            Admins.traffic: func.coalesce(Admins.traffic, 0) + added_traffic,
            Admins.initial_traffic: func.coalesce(Admins.initial_traffic, 0) + added_traffic,
        },
        synchronize_session=False,
    )
    db.commit()


def set_suspended_reason(db: Session, admin: Admins, reason: str | None) -> None:
    """Record (or clear) why this admin's panel login is locked.

    The password swap in backend/bot/access_lock.py is what keeps them out;
    this is what login says instead of a bare "incorrect password", and what
    the Admins page shows as a badge.
    """
    admin.suspended_reason = reason
    db.commit()


def update_marzban_password(db: Session, admin: Admins, new_password: str) -> None:
    """Update the panel-side copy of the admin's Marzban password and their
    web-panel login hash so the new password works everywhere at once."""
    admin.marzban_password = new_password
    admin.hashed_password = hash_password(new_password)
    db.commit()


def get_all_panels(db: Session):
    return db.query(Panels).all()


def get_panel_by_name(db: Session, name: str) -> Panels | None:
    return db.query(Panels).filter(Panels.name == name).first()


def add_panel(db: Session, panel_input: PanelInput) -> None:
    panel = Panels(
        panel_type=panel_input.panel_type,
        name=panel_input.name,
        url=panel_input.url,
        sub_url=panel_input.sub_url,
        username=panel_input.username,
        password=panel_input.password,
        token=panel_input.token,
        is_active=panel_input.is_active,
    )
    db.add(panel)
    db.commit()
    db.refresh(panel)


def update_panel_values(db: Session, panel_id: int, panel_input: PanelInput) -> bool:
    panel = db.query(Panels).filter(Panels.id == panel_id).first()
    if panel:
        panel.panel_type = panel_input.panel_type
        panel.name = panel_input.name
        panel.url = panel_input.url
        panel.sub_url = panel_input.sub_url
        panel.username = panel_input.username
        panel.password = panel_input.password
        panel.token = panel_input.token
        db.commit()
        return True
    return False


def remove_panel(db: Session, panel_id: int) -> bool:
    panel = db.query(Panels).filter(Panels.id == panel_id).first()
    if panel:
        db.delete(panel)
        db.commit()
        return True
    return False


def get_panel_by_id(db: Session, panel_id: int):
    return db.query(Panels).filter(Panels.id == panel_id).first()


def change_panel_status(db: Session, panel_id: int) -> bool:
    panel = db.query(Panels).filter(Panels.id == panel_id).first()
    if panel:
        panel.is_active = not panel.is_active
        db.commit()
        return True
    return False


def get_news(db: Session):
    return db.query(News).all()


def add_news(db: Session, message: str | None) -> News:
    news = News(message=message, created_at=datetime.utcnow())
    db.add(news)
    db.commit()
    db.refresh(news)
    return news


def delete_news(db: Session, id: int) -> None:
    from backend.utils.banners import delete_banner

    news = db.query(News).filter(News.id == id).first()
    if news:
        db.delete(news)
        db.commit()
        delete_banner(id)


def add_user_in_sanaei_table(db: Session, username: str, owner: str) -> None:
    sanaei = SanaeiUsers(username=username, owner=owner)
    db.add(sanaei)
    db.commit()
    db.refresh(sanaei)


def remove_user_from_sanaei_table(db: Session, username: str) -> None:
    sanaei_user = db.query(SanaeiUsers).filter(SanaeiUsers.username == username).first()
    if sanaei_user:
        db.delete(sanaei_user)
        db.commit()


def get_user_from_sanaei_table(db: Session, username: str) -> SanaeiUsers | None:
    return db.query(SanaeiUsers).filter(SanaeiUsers.username == username).first()


def get_all_users_from_sanaei_table(db: Session) -> list[SanaeiUsers] | None:
    return db.query(SanaeiUsers).all()


def get_marzban_users_grouped(db: Session) -> dict[str, dict[str, MarzbanUsers]]:
    """Every accounted-for Marzban user, bucketed by owning reseller."""
    grouped: dict[str, dict[str, MarzbanUsers]] = {}
    for row in db.query(MarzbanUsers).all():
        grouped.setdefault(row.owner, {})[row.username] = row
    return grouped


def get_marzban_user(db: Session, owner: str, username: str) -> MarzbanUsers | None:
    """The single ledger row for (owner, username), or None if it isn't tracked."""
    return (
        db.query(MarzbanUsers)
        .filter(MarzbanUsers.owner == owner, MarzbanUsers.username == username)
        .first()
    )


def record_marzban_user(
    db: Session, username: str, owner: str, data_limit: int = 0, source: str = "bot"
) -> MarzbanUsers:
    """Remember that `owner` is accounted for owning `username`.

    Upsert rather than insert: a user whose limit is raised later must keep
    one row, because the sync charges the delta against that stored limit.
    """
    row = (
        db.query(MarzbanUsers)
        .filter(MarzbanUsers.owner == owner, MarzbanUsers.username == username)
        .first()
    )
    if row is None:
        row = MarzbanUsers(
            username=username, owner=owner, data_limit=data_limit, source=source
        )
        db.add(row)
    else:
        row.data_limit = data_limit
        if source:
            row.source = source
    db.commit()
    db.refresh(row)
    return row


def delete_marzban_user(db: Session, owner: str, username: str) -> None:
    row = (
        db.query(MarzbanUsers)
        .filter(MarzbanUsers.owner == owner, MarzbanUsers.username == username)
        .first()
    )
    if row is not None:
        db.delete(row)
        db.commit()

def add_user_in_guard_table(db: Session, username: str, owner: str) -> None:
    user = SanaeiUsers(username=username, owner=owner)
    db.add(user)
    db.commit()
    db.refresh(user)

def remove_user_from_guard_table(db: Session, username: str) -> None:
    user = db.query(SanaeiUsers).filter(SanaeiUsers.username == username).first()
    if user:
        db.delete(user)
        db.commit()

def get_user_from_guard_table(db:Session):
    return db.query(SanaeiUsers).all()


def get_all_servers(db: Session):
    return db.query(Servers).order_by(Servers.sort_order, Servers.id).all()


def get_server_by_id(db: Session, server_id: int) -> Servers | None:
    return db.query(Servers).filter(Servers.id == server_id).first()


def get_server_by_token(db: Session, token: str) -> Servers | None:
    return db.query(Servers).filter(Servers.token == token).first()


def add_server(db: Session, name: str) -> Servers:
    last = db.query(Servers.sort_order).order_by(Servers.sort_order.desc()).first()
    server = Servers(name=name, token=token_hex(24), sort_order=(last[0] if last else 0) + 1)
    db.add(server)
    db.commit()
    db.refresh(server)
    return server


def reorder_servers(db: Session, ordered_ids: list[int]) -> bool:
    servers = {s.id: s for s in db.query(Servers).filter(Servers.id.in_(ordered_ids))}
    if len(servers) != len(ordered_ids):
        return False
    for index, server_id in enumerate(ordered_ids):
        servers[server_id].sort_order = index
    db.commit()
    return True


def rename_server(db: Session, server_id: int, name: str) -> bool:
    server = get_server_by_id(db, server_id)
    if server:
        server.name = name
        db.commit()
        return True
    return False


def remove_server(db: Session, server_id: int) -> bool:
    server = get_server_by_id(db, server_id)
    if server:
        db.delete(server)
        db.commit()
        return True
    return False


def request_server_reboot(db: Session, server_id: int) -> bool:
    server = get_server_by_id(db, server_id)
    if server:
        server.reboot_requested = True
        db.commit()
        return True
    return False


def record_server_heartbeat(db: Session, server: Servers, metrics: dict) -> bool:
    server.last_seen_at = datetime.utcnow()
    server.cpu_percent = metrics.get("cpu_percent")
    server.cpu_cores = metrics.get("cpu_cores")
    server.ram_used = metrics.get("ram_used")
    server.ram_total = metrics.get("ram_total")
    server.swap_used = metrics.get("swap_used")
    server.swap_total = metrics.get("swap_total")
    server.disk_used = metrics.get("disk_used")
    server.disk_total = metrics.get("disk_total")

    reboot_pending = bool(server.reboot_requested)
    if reboot_pending:
        server.reboot_requested = False

    db.commit()
    return reboot_pending

# ---------------------------------------------------------------- telegram bots


def get_all_bots(db: Session) -> list[TelegramBots]:
    return db.query(TelegramBots).order_by(TelegramBots.id).all()


def get_bots_for_admin(db: Session, admin_id: int) -> list[TelegramBots]:
    return (
        db.query(TelegramBots)
        .filter(TelegramBots.admin_id == admin_id, TelegramBots.is_active.is_(True))
        .order_by(TelegramBots.id)
        .all()
    )


def get_bot_by_id(db: Session, bot_id: int) -> TelegramBots | None:
    return db.query(TelegramBots).filter(TelegramBots.id == bot_id).first()


def get_bot_by_name(db: Session, name: str) -> TelegramBots | None:
    return db.query(TelegramBots).filter(TelegramBots.name == name).first()


def add_bot(db: Session, **values) -> TelegramBots:
    bot = TelegramBots(**values)
    db.add(bot)
    db.commit()
    db.refresh(bot)
    return bot


def update_bot(db: Session, bot: TelegramBots, **values) -> TelegramBots:
    if any(key in values and values[key] != getattr(bot, key) for key in ("admin_id", "url")):
        _disable_maintenance(db, bot_id=bot.id)
    for key, value in values.items():
        setattr(bot, key, value)
    db.commit()
    db.refresh(bot)
    return bot


def remove_bot(db: Session, bot_id: int) -> bool:
    bot = get_bot_by_id(db, bot_id)
    if not bot:
        return False
    _disable_maintenance(db, bot_id=bot_id)
    db.delete(bot)
    db.commit()
    return True
