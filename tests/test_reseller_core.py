"""«نماینده» (reseller): the data model, attach/detach guards, grants, locks,
the weekly grant invoice and metered billing.

Everything runs against the shared temp database of the `rs` fixture; the
panel's own databases are never touched.
"""

import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from backend.bot import access_lock, db, metering, reseller, reseller_billing, texts
from backend.bot.reseller import GB, ResellerError

NOW = datetime(2026, 12, 18, 5, 0, tzinfo=timezone.utc)  # a Friday
STAMP = "2026-50"


def run(coro):
    return asyncio.run(coro)


class FakeBot:
    def __init__(self):
        self.sent: list[tuple[int, str]] = []

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append((chat_id, text))


# ------------------------------------------------------------------ schema


def test_the_schema_is_idempotent_and_complete(ledger):
    ledger.init_db()
    ledger.init_db()
    with ledger._connect() as conn:
        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"resellers", "reseller_members", "reseller_panels", "reseller_grants", "reseller_codes",
            "reseller_meter_parts"} <= tables


def test_the_reseller_reads_are_empty_before_the_tables_exist(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "bot_config", SimpleNamespace(sqlite_path=str(tmp_path / "empty.db")))
    assert reseller.is_member("x") is False
    assert reseller.is_member_telegram(5) is False
    assert reseller.member_telegram_ids() == set()
    assert reseller.topup_redirect_bot("x") is None
    assert reseller.dashboard_context(1) is None
    assert reseller.list_resellers() == []


# ------------------------------------------------------------------ promoting


def test_granting_makes_a_reseller_with_a_slug_and_panels(rs):
    rs.panel("p2")
    boss = rs.make_reseller("boss", panels=["p1", "p2"], telegram_id=900)
    row = reseller.get_active(boss)
    assert row["slug"] == "boss" and row["theme"] == "purple" and row["brand_name"] == "boss"
    assert reseller.allowed_panels(boss) == ["p1", "p2"]
    assert reseller.is_reseller(boss) and reseller.is_reseller("boss")
    assert reseller.active_by_username("boss")["admin_id"] == boss


def test_granting_refuses_unknown_panels_other_panel_types_members_and_repeats(rs):
    rs.panel("sanaei", panel_type="3x-ui")
    a = rs.admin("alice")
    with pytest.raises(ResellerError):
        reseller.grant_reseller(a, panels=["nope"])
    with pytest.raises(ResellerError):
        reseller.grant_reseller(a, panels=["sanaei"])
    with pytest.raises(ResellerError):
        reseller.grant_reseller(a, panels=[])
    reseller.grant_reseller(a, panels=["p1"])
    with pytest.raises(ResellerError) as again:
        reseller.grant_reseller(a, panels=["p1"])
    assert again.value.code == "conflict"
    boss = rs.make_reseller("boss2")
    member = rs.make_member(boss, "mem")
    with pytest.raises(ResellerError) as nested:
        reseller.grant_reseller(member, panels=["p1"])
    assert nested.value.code == "conflict"


def test_slugs_are_unique_and_valid(rs):
    first = rs.make_reseller("shop")
    other = rs.admin("Shop_2")
    row = reseller.grant_reseller(other, panels=["p1"])
    assert row["slug"] != reseller.get_active(first)["slug"]
    assert reseller.SLUG_RE.fullmatch(row["slug"])


# ------------------------------------------------------------------ attach / detach guards


def test_attach_and_detach_round_trip(rs):
    boss = rs.make_reseller("boss")
    member = rs.admin("mem")
    attached = run(reseller.attach(boss, member, by=1))
    assert attached["username"] == "mem"
    assert reseller.is_member("mem") and reseller.reseller_of_admin("mem")["admin_id"] == boss
    run(reseller.detach(boss, member))
    assert not reseller.is_member("mem")


@pytest.mark.parametrize("mode", ["metered", "consumption", "weekly"])
def test_attach_refuses_an_admin_on_another_billing_mode(rs, mode):
    boss = rs.make_reseller("boss")
    member = rs.admin("mem")
    if mode == "metered":
        rs.execute(
            "INSERT INTO metered_accounts (admin_id, username, panel, enabled) VALUES (?, 'mem', 'p1', 1)", (member,)
        )
    elif mode == "consumption":
        rs.execute("INSERT INTO consumption_accounts (admin_id, username, panel) VALUES (?, 'mem', 'p1')", (member,))
    else:
        db.set_weekly_mode("mem", "delayed")
    with pytest.raises(ResellerError) as refused:
        run(reseller.attach(boss, member))
    assert refused.value.code == "conflict"
    assert not reseller.is_member("mem")


def test_attach_refuses_resellers_double_membership_and_self(rs):
    a = rs.make_reseller("a")
    b = rs.make_reseller("b")
    plain = rs.admin("plain")
    with pytest.raises(ResellerError):
        run(reseller.attach(a, b))  # a reseller cannot become a member
    with pytest.raises(ResellerError):
        run(reseller.attach(a, a))
    run(reseller.attach(a, plain))
    with pytest.raises(ResellerError):
        run(reseller.attach(b, plain))  # already someone's member
    with pytest.raises(ResellerError) as missing:
        run(reseller.attach(a, 424242))
    assert missing.value.code == "not_found"


def test_a_member_cannot_be_made_metered_or_put_on_credit_through_the_bot_checks(rs):
    boss = rs.make_reseller("boss")
    member = rs.make_member(boss, "mem")
    with rs.db._connect() as conn:
        with pytest.raises(metering.MeteringError):
            metering._check_can_enable(conn, member)


def test_revoking_returns_every_member_and_keeps_the_ledger(rs):
    boss = rs.make_reseller("boss", telegram_id=900)
    m1, m2 = rs.make_member(boss, "m1"), rs.make_member(boss, "m2")
    reseller.grant_volume(boss, m1, 10)
    detached = run(reseller.revoke(boss))
    assert sorted(detached) == ["m1", "m2"]
    assert not reseller.is_member("m1") and not reseller.is_reseller(boss)
    assert reseller.active_by_username("boss") is None
    assert rs.one("SELECT COUNT(*) AS n FROM reseller_grants")["n"] == 1  # the debt survives
    with pytest.raises(ResellerError):
        run(reseller.revoke(boss))


def test_regranting_a_revoked_reseller_keeps_their_branding_but_not_their_members(rs):
    boss = rs.make_reseller("boss")
    member = rs.make_member(boss, "mem")
    reseller.update_settings(boss, {"brand_name": "Acme", "theme": "green"})
    run(reseller.revoke(boss))
    row = reseller.grant_reseller(boss, panels=["p1"])
    assert row["brand_name"] == "Acme" and row["theme"] == "green" and row["slug"] == "boss"
    assert not reseller.is_member(member)


# ------------------------------------------------------------------ grants


def test_a_grant_raises_the_members_volume_and_records_the_ledger_row_together(rs):
    boss = rs.make_reseller("boss")
    member = rs.make_member(boss, "mem", traffic=5 * GB)
    result = reseller.grant_volume(boss, member, 12.5)
    assert result["added_bytes"] == int(12.5 * GB)
    row = rs.one("SELECT traffic, initial_traffic FROM admins WHERE id = ?", (member,))
    assert row["traffic"] == 5 * GB + int(12.5 * GB)
    ledger_rows = rs.query("SELECT * FROM reseller_grants")
    assert [(g["reseller_id"], g["admin_id"], g["bytes"], g["source"], g["invoice_id"]) for g in ledger_rows] == [
        # A prepaid reseller's grant is covered by their own balance, so it is
        # marked as such and never enters a weekly invoice.
        (boss, member, int(12.5 * GB), "grant", reseller.PREPAID_COVERED)
    ]


@pytest.mark.parametrize("bad", [0, -1, float("nan"), float("inf"), 10**9])
def test_grant_rejects_nonsense_amounts_without_a_trace(rs, bad):
    boss = rs.make_reseller("boss")
    member = rs.make_member(boss, "mem")
    with pytest.raises(ResellerError):
        reseller.grant_volume(boss, member, bad)
    assert rs.one("SELECT COUNT(*) AS n FROM reseller_grants")["n"] == 0
    assert rs.one("SELECT traffic FROM admins WHERE id = ?", (member,))["traffic"] == 0


def test_a_failed_ledger_write_leaves_the_volume_untouched(rs, monkeypatch):
    boss = rs.make_reseller("boss")
    member = rs.make_member(boss, "mem")

    def explode(*_a, **_k):
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(reseller, "record_grant", explode)
    with pytest.raises(sqlite3.OperationalError):
        reseller.grant_volume(boss, member, 5)
    assert rs.one("SELECT traffic FROM admins WHERE id = ?", (member,))["traffic"] == 0


def test_a_grant_to_a_non_member_or_anothers_member_is_refused(rs):
    a, b = rs.make_reseller("a"), rs.make_reseller("b")
    theirs = rs.make_member(b, "theirs")
    plain = rs.admin("plain")
    for target in (theirs, plain, 987654):
        with pytest.raises(ResellerError) as refused:
            reseller.grant_volume(a, target, 5)
        assert refused.value.code == "not_found"
    assert rs.one("SELECT COUNT(*) AS n FROM reseller_grants")["n"] == 0


def test_creating_a_member_enforces_the_allowed_panels_and_records_the_initial_gb(rs, monkeypatch):
    rs.panel("p2")
    boss = rs.make_reseller("boss", panels=["p1"])
    created = []

    async def fake_create_admin(*, username, password, panel, traffic_gb, expiry_days, telegram_id):
        rs.admin(username, panel=panel, telegram_id=telegram_id, traffic=int(traffic_gb * GB))
        created.append((username, panel, traffic_gb))
        return {}

    monkeypatch.setattr("backend.bot.panel_client.create_admin", fake_create_admin)
    with pytest.raises(ResellerError) as wrong_panel:
        run(reseller.create_member(boss, username="newbie", password="Passw0rd!x", panel="p2", gb=10))
    assert wrong_panel.value.code == "forbidden" and not created

    member = run(reseller.create_member(boss, username="newbie", password="Passw0rd!x", panel="p1", gb=10))
    assert created == [("newbie", "p1", 10)]
    assert member["username"] == "newbie" and reseller.is_member("newbie")
    grant = rs.one("SELECT * FROM reseller_grants")
    assert (grant["reseller_id"], grant["bytes"], grant["source"]) == (boss, 10 * GB, "create")

    with pytest.raises(ResellerError):
        run(reseller.create_member(boss, username="newbie", password="Passw0rd!x", panel="p1", gb=1))  # taken
    with pytest.raises(ResellerError):
        run(reseller.create_member(boss, username="x y", password="Passw0rd!x", panel="p1", gb=1))
    with pytest.raises(ResellerError):
        run(reseller.create_member(boss, username="fine1", password="short", panel="p1", gb=1))


def test_a_failed_marzban_create_leaves_no_member_and_no_grant(rs, monkeypatch):
    from backend.bot.panel_client import PanelClientError

    boss = rs.make_reseller("boss")

    async def broken(**_kw):
        raise PanelClientError("marzban said no")

    monkeypatch.setattr("backend.bot.panel_client.create_admin", broken)
    with pytest.raises(ResellerError) as failed:
        run(reseller.create_member(boss, username="newbie", password="Passw0rd!x", panel="p1", gb=10))
    assert failed.value.code == "upstream"
    assert rs.one("SELECT COUNT(*) AS n FROM reseller_grants")["n"] == 0
    assert rs.one("SELECT COUNT(*) AS n FROM reseller_members")["n"] == 0


# ------------------------------------------------------------------ locks


def test_lock_and_unlock_by_the_reseller_use_the_reseller_reason(rs):
    boss = rs.make_reseller("boss")
    member = rs.make_member(boss, "mem")
    run(reseller.lock_member(boss, member))
    lock = db.get_admin_lock("mem")
    assert lock["reason"] == "reseller"
    assert rs.one("SELECT suspended_reason FROM admins WHERE id = ?", (member,))["suspended_reason"] == "reseller"
    with pytest.raises(ResellerError):
        run(reseller.lock_member(boss, member))  # already locked
    run(reseller.unlock_member(boss, member))
    assert db.get_admin_lock("mem") is None
    assert rs.one("SELECT hashed_password FROM admins WHERE id = ?", (member,))["hashed_password"] == "h"
    with pytest.raises(ResellerError) as not_locked:
        run(reseller.unlock_member(boss, member))
    assert not_locked.value.code == "conflict"


def test_the_access_lock_tick_never_releases_a_reseller_lock(rs, monkeypatch):
    monkeypatch.setattr(access_lock, "bot_config", SimpleNamespace(superadmin_id_list=[1]))
    boss = rs.make_reseller("boss")
    member = rs.make_member(boss, "mem")
    run(reseller.lock_member(boss, member))
    bot = FakeBot()
    for _ in range(3):
        run(access_lock.tick(bot))
    assert db.get_admin_lock("mem")["reason"] == "reseller"  # no debt anywhere, still locked
    assert bot.sent == []  # and nobody was messaged about it
    assert run(access_lock.release_if_clear(bot, "mem")) is False
    assert db.get_admin_lock("mem") is not None
    assert run(access_lock.force_release_if_locked(bot, "mem")) is False
    assert db.get_admin_lock("mem") is not None


def test_a_billing_lock_is_still_released_by_the_tick_and_not_by_the_reseller(rs, monkeypatch):
    monkeypatch.setattr(access_lock, "bot_config", SimpleNamespace(superadmin_id_list=[1]))
    boss = rs.make_reseller("boss")
    member = rs.make_member(boss, "mem", telegram_id=555)
    run(access_lock.lock_admin(FakeBot(), "mem", "unpaid_invoice"))
    assert run(access_lock.unlock_by_reseller("mem")) == "not_reseller_lock"
    with pytest.raises(ResellerError) as refused:
        run(reseller.unlock_member(boss, member))
    assert refused.value.code == "forbidden"
    run(access_lock.tick(FakeBot()))  # nothing owed any more
    assert db.get_admin_lock("mem") is None


def test_the_superadmin_can_still_unlock_a_reseller_lock_by_hand(rs, monkeypatch):
    monkeypatch.setattr(access_lock, "bot_config", SimpleNamespace(superadmin_id_list=[1]))
    boss = rs.make_reseller("boss")
    member = rs.make_member(boss, "mem")
    run(reseller.lock_member(boss, member))
    assert run(access_lock.unlock_by_reseller("nobody")) == "not_locked"
    assert run(access_lock.manual_unlock(FakeBot(), "mem")) is not False
    assert db.get_admin_lock("mem") is None


def test_detaching_or_revoking_lifts_the_reseller_lock(rs):
    boss = rs.make_reseller("boss")
    m1, m2 = rs.make_member(boss, "m1"), rs.make_member(boss, "m2")
    run(reseller.lock_member(boss, m1))
    run(reseller.lock_member(boss, m2))
    run(reseller.detach(boss, m1))
    assert db.get_admin_lock("m1") is None
    run(reseller.revoke(boss))
    assert db.get_admin_lock("m2") is None


def test_enable_disable_and_a_foreign_member_is_not_found(rs):
    a, b = rs.make_reseller("a"), rs.make_reseller("b")
    mine, theirs = rs.make_member(a, "mine"), rs.make_member(b, "theirs")
    reseller.set_member_active(a, mine, False)
    assert rs.one("SELECT is_active FROM admins WHERE id = ?", (mine,))["is_active"] == 0
    reseller.set_member_active(a, mine, True)
    assert rs.one("SELECT is_active FROM admins WHERE id = ?", (mine,))["is_active"] == 1
    with pytest.raises(ResellerError) as foreign:
        reseller.set_member_active(a, theirs, False)
    assert foreign.value.code == "not_found"
    assert rs.one("SELECT is_active FROM admins WHERE id = ?", (theirs,))["is_active"] == 1
    with pytest.raises(ResellerError):
        run(reseller.lock_member(a, theirs))
    assert db.get_admin_lock("theirs") is None


# ------------------------------------------------------------------ settings


def test_settings_are_validated_and_themes_never_include_red(rs):
    boss = rs.make_reseller("boss")
    saved = reseller.update_settings(boss, {
        "brand_name": "  Acme  VPN ", "theme": "blue", "card_number": "6037-9911-2233-4455",
        "card_holder": "Ali", "min_gb": 5, "max_gb": 500, "price_per_gb": 1500,
    })
    assert saved["brand_name"].startswith("Acme") and saved["brand_name"] == saved["brand_name"].strip()
    assert saved["theme"] == "blue" and saved["card_number"].replace(" ", "") == "6037991122334455"
    assert "red" not in reseller.THEMES
    for bad in ({"theme": "red"}, {"brand_name": ""}, {"brand_name": "x" * 500}, {"card_number": "abc"},
                {"min_gb": -1}, {"price_per_gb": 10**12}, {"min_gb": 50, "max_gb": 5}, {"bf_ends_at": "garbage"}):
        with pytest.raises(ResellerError):
            reseller.update_settings(boss, bad)


def test_discount_codes_are_per_reseller_and_bounded(rs):
    a, b = rs.make_reseller("a"), rs.make_reseller("b")
    reseller.add_code(a, "eid20", 20)
    reseller.add_code(b, "EID20", 30)  # same code, another reseller: allowed
    with pytest.raises(ResellerError) as dup:
        reseller.add_code(a, "EID20", 5)
    assert dup.value.code == "conflict"
    for bad in (0, 91, -5, "x"):
        with pytest.raises(ResellerError):
            reseller.add_code(a, "BAD1", bad)
    with pytest.raises(ResellerError):
        reseller.add_code(a, "no spaces!", 10)
    assert [c["code"] for c in reseller.list_codes(a)] == ["EID20"]
    assert reseller.update_code(a, "EID20", percent=25, enabled=False)["percent"] == 25
    with pytest.raises(ResellerError):
        reseller.update_code(a, "MISSING", percent=5)
    reseller.delete_code(a, "EID20")
    assert reseller.list_codes(a) == [] and len(reseller.list_codes(b)) == 1


# ------------------------------------------------------------------ weekly grant invoice


@pytest.fixture()
def priced(rs):
    db.set_setting("price_per_gb", "3000")
    return rs


def _invoices():
    with db._connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM invoices ORDER BY id")]


def _legacy_grant(rs, reseller_id, member_id, gb=10):
    rs.execute(
        "INSERT INTO reseller_grants (reseller_id, admin_id, bytes, source, at, invoice_id) "
        "VALUES (?, ?, ?, 'grant', ?, NULL)",
        (reseller_id, member_id, int(gb * GB), "2026-11-01T00:00:00+00:00"),
    )


def test_the_weekly_invoice_is_exactly_gb_times_price_and_marks_the_rows(priced):
    # Legacy unpaid rows still receive one weekly invoice.
    boss = priced.make_reseller("boss", telegram_id=900, billing="billed_later")
    m1, m2 = priced.make_member(boss, "m1"), priced.make_member(boss, "m2")
    _legacy_grant(priced, boss, m1, 10)
    _legacy_grant(priced, boss, m2, 2.5)
    _legacy_grant(priced, boss, m1, 7.5)
    bot = FakeBot()
    assert run(reseller_billing.run_weekly(bot, STAMP, NOW)) == 1
    [invoice] = _invoices()
    assert invoice["amount"] == round(20 * 3000)
    assert invoice["telegram_id"] == 900 and invoice["admin_username"] == "boss"
    assert invoice["week_stamp"] == "r:" + STAMP and invoice["usage_gb"] == 20 and invoice["billing_kind"] == "usage_traffic"
    rows = priced.query("SELECT invoice_id FROM reseller_grants")
    assert {r["invoice_id"] for r in rows} == {invoice["id"]}
    assert any(chat == 900 for chat, _ in bot.sent)  # the reseller was told


def test_the_weekly_invoice_is_idempotent_and_later_grants_wait_for_the_next_week(priced):
    boss = priced.make_reseller("boss", telegram_id=900, billing="billed_later")
    member = priced.make_member(boss, "m1")
    _legacy_grant(priced, boss, member, 10)
    run(reseller_billing.run_weekly(FakeBot(), STAMP, NOW))
    run(reseller_billing.run_weekly(FakeBot(), STAMP, NOW))  # a second run the same Friday
    assert len(_invoices()) == 1
    reseller.grant_volume(boss, member, 4)  # new grants are paid from balance, not deferred
    run(reseller_billing.run_weekly(FakeBot(), STAMP, NOW))  # same stamp again: still one invoice
    assert len(_invoices()) == 1
    assert priced.one("SELECT COUNT(*) AS n FROM reseller_grants WHERE invoice_id IS NULL")["n"] == 0
    run(reseller_billing.run_weekly(FakeBot(), "2026-51", NOW + timedelta(days=7)))
    invoices = _invoices()
    assert [i["amount"] for i in invoices] == [30000]
    assert priced.one("SELECT COUNT(*) AS n FROM reseller_grants WHERE invoice_id IS NULL")["n"] == 0


def test_no_grants_means_no_invoice_and_no_message(priced):
    boss = priced.make_reseller("boss", telegram_id=900)
    priced.make_member(boss, "m1")
    bot = FakeBot()
    run(reseller_billing.run_weekly(bot, STAMP, NOW))
    assert _invoices() == [] and bot.sent == []


def test_a_revoked_reseller_still_owes_what_they_handed_out(priced):
    boss = priced.make_reseller("boss", telegram_id=900, billing="billed_later")
    member = priced.make_member(boss, "m1")
    _legacy_grant(priced, boss, member, 10)
    run(reseller.revoke(boss))
    run(reseller_billing.run_weekly(FakeBot(), STAMP, NOW))
    assert [i["amount"] for i in _invoices()] == [30000]


def test_a_reseller_without_a_telegram_id_is_skipped_and_the_grants_wait(priced):
    no_tg = priced.make_reseller("notg", billing="billed_later")
    member = priced.make_member(no_tg, "m1")
    _legacy_grant(priced, no_tg, member, 10)
    bot = FakeBot()
    run(reseller_billing.run_weekly(bot, STAMP, NOW))
    assert _invoices() == []
    assert priced.one("SELECT COUNT(*) AS n FROM reseller_grants WHERE invoice_id IS NULL")["n"] == 1  # kept for later
    priced.execute("UPDATE admins SET telegram_id = 77 WHERE id = ?", (no_tg,))
    run(reseller_billing.run_weekly(bot, STAMP, NOW))  # once they can be reached the same week still bills
    assert [i["amount"] for i in _invoices()] == [30000]


def test_with_no_price_set_nothing_is_invoiced_and_the_grants_wait(rs):
    boss = rs.make_reseller("boss", telegram_id=900, billing="billed_later")
    _legacy_grant(rs, boss, rs.make_member(boss, "m1"), 10)
    run(reseller_billing.run_weekly(FakeBot(), STAMP, NOW))
    assert _invoices() == []
    assert rs.one("SELECT COUNT(*) AS n FROM reseller_grants WHERE invoice_id IS NULL")["n"] == 1


def test_an_observer_reseller_is_never_invoiced(priced):
    boss = priced.make_reseller("boss", telegram_id=900, billing="billed_later")
    _legacy_grant(priced, boss, priced.make_member(boss, "m1"), 10)
    db.mark_observer_admin("boss")
    assert db.is_observer_admin("boss")
    run(reseller_billing.run_weekly(FakeBot(), STAMP, NOW))
    assert _invoices() == []


def test_the_weekly_tick_leaves_no_trace_when_there_are_no_resellers(ledger, monkeypatch):
    from backend.bot import weekly

    friday_8 = datetime(2026, 12, 18, 8, 5, tzinfo=weekly.TEHRAN)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return friday_8

    for name in ("send_invoice_reminders", "send_reminders", "run_settlement", "send_overdue_reminders"):
        async def noop(*_a, _name=name, **_k):
            return 0

        monkeypatch.setattr(weekly, name, noop)
    monkeypatch.setattr(weekly, "datetime", Clock)
    run(weekly.tick(FakeBot()))
    assert db.get_setting("reseller_billing_week") is None
    assert db.get_setting("weekly_settlement_week") is not None  # the existing cadence ran as before


def test_the_weekly_tick_bills_resellers_once_per_week(priced, monkeypatch):
    from backend.bot import weekly

    friday_8 = datetime(2026, 12, 18, 8, 5, tzinfo=weekly.TEHRAN)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return friday_8

    for name in ("send_invoice_reminders", "send_reminders", "run_settlement", "send_overdue_reminders"):
        async def noop(*_a, **_k):
            return 0

        monkeypatch.setattr(weekly, name, noop)
    monkeypatch.setattr(weekly, "datetime", Clock)
    boss = priced.make_reseller("boss", telegram_id=900, billing="billed_later")
    member = priced.make_member(boss, "m1")
    _legacy_grant(priced, boss, member, 10)
    bot = FakeBot()
    run(weekly.tick(bot))
    run(weekly.tick(bot))
    assert len(_invoices()) == 1
    assert db.get_setting("reseller_billing_week") == weekly._week_stamp(friday_8)


# ------------------------------------------------------------------ metered resellers


class FakeMarzban:
    counters: dict[str, dict[str, int]] = {}  # url -> {username: raw}

    def __init__(self, url, username, password, inbounds=None):
        self.url = url

    async def get_admin_usages(self):
        return dict(FakeMarzban.counters.get(self.url, {}))

    async def get_all_users_paginated(self, page_size=500, page_delay=0.0, *, owners=None):
        return []


@pytest.fixture()
def marz(priced, monkeypatch):
    monkeypatch.setattr(metering, "MarzbanAPI", FakeMarzban)
    FakeMarzban.counters = {}
    return priced


def _effective(admin_id):
    with db._connect() as conn:
        return metering.effective(metering.account(conn, admin_id))


def test_a_metered_reseller_is_not_invoiced_for_grants_and_counts_all_member_usage(marz):
    marz.panel("p2")
    boss = marz.make_reseller("boss", panels=["p1", "p2"], telegram_id=900)
    own = marz.make_member(boss, "own", panel="p1")
    far = marz.make_member(boss, "far", panel="p2")
    FakeMarzban.counters = {
        "http://p1.test": {"Boss": 100 * GB, "own": 10 * GB},
        "http://p2.test": {"far": 40 * GB},
    }
    run(metering.enable(boss, by=1, now=NOW))
    assert _effective(boss) == 100 * GB
    FakeMarzban.counters["http://p1.test"]["Boss"] += 3 * GB
    FakeMarzban.counters["http://p1.test"]["own"] += 5 * GB
    FakeMarzban.counters["http://p2.test"]["far"] += 7 * GB
    run(metering.poll(NOW))
    assert _effective(boss) == (100 + 3 + 5 + 7) * GB
    run(metering.poll(NOW))  # polling again counts nothing twice
    assert _effective(boss) == 115 * GB

    reseller.grant_volume(boss, own, 50)
    run(reseller_billing.run_weekly(FakeBot(), STAMP, NOW))
    assert [i for i in _invoices() if i["week_stamp"] == "r:" + STAMP] == []
    assert marz.one("SELECT invoice_id FROM reseller_grants")["invoice_id"] == 0  # covered by metering, not billed


def test_metered_reseller_enable_does_not_create_quota_credit(marz, monkeypatch):
    boss = marz.make_reseller("boss", panels=["p1"], telegram_id=900)
    FakeMarzban.counters = {"http://p1.test": {"boss": 0}}

    async def outstanding_quota(*_args):
        return [{"data_limit": 80 * GB, "used_traffic": 0}]

    monkeypatch.setattr(metering, "_owned_users", outstanding_quota)
    assert run(metering.preview_enable(boss))["credit_bytes"] == 0
    info = run(metering.enable(boss, by=1, now=NOW))
    assert info["credit_bytes"] == 0
    with db._connect() as conn:
        assert metering.account(conn, boss)["credit"] == 0


def test_a_member_counter_reset_is_counted_from_zero_not_subtracted(marz):
    boss = marz.make_reseller("boss", telegram_id=900)
    marz.make_member(boss, "own")
    FakeMarzban.counters = {"http://p1.test": {"boss": 0, "own": 50 * GB}}
    run(metering.enable(boss, by=1, now=NOW))
    FakeMarzban.counters["http://p1.test"]["own"] = 80 * GB
    run(metering.poll(NOW))
    assert _effective(boss) == 30 * GB
    FakeMarzban.counters["http://p1.test"]["own"] = 4 * GB  # Marzban reset its usage counter
    run(metering.poll(NOW))
    assert _effective(boss) == 34 * GB


def test_attaching_and_detaching_a_member_of_a_metered_reseller_does_not_bill_their_history(marz):
    boss = marz.make_reseller("boss", telegram_id=900)
    FakeMarzban.counters = {"http://p1.test": {"boss": 0, "late": 900 * GB}}
    run(metering.enable(boss, by=1, now=NOW))
    late = marz.admin("late")
    run(reseller.attach(boss, late))
    run(metering.poll(NOW))
    assert _effective(boss) == 0  # the 900 GB they had used before joining is not the reseller's
    FakeMarzban.counters["http://p1.test"]["late"] += 6 * GB
    run(reseller.detach(boss, late))  # usage up to the detach still counts
    assert _effective(boss) == 6 * GB
    FakeMarzban.counters["http://p1.test"]["late"] += 50 * GB
    run(metering.poll(NOW))
    assert _effective(boss) == 6 * GB  # nothing after


def test_attaching_to_a_non_metered_reseller_never_calls_marzban(rs, monkeypatch):
    class Boom:
        def __init__(self, *a, **k):
            raise AssertionError("must not read Marzban")

    monkeypatch.setattr(metering, "MarzbanAPI", Boom)
    boss = rs.make_reseller("boss")
    member = rs.admin("mem")
    run(reseller.attach(boss, member))
    run(reseller.detach(boss, member))
    run(metering.poll(NOW))


# ------------------------------------------------------------------ deleting an admin


def test_deleting_a_member_or_a_reseller_cleans_the_reseller_tables(rs, db_session):
    from backend.db import crud

    boss = rs.make_reseller("boss")
    m1, m2 = rs.make_member(boss, "m1"), rs.make_member(boss, "m2")
    run(reseller.lock_member(boss, m2))
    assert crud.remove_admin(rs.factory(), m1) is True
    assert not reseller.is_member("m1")
    assert crud.remove_admin(rs.factory(), boss) is True
    assert rs.one("SELECT status FROM resellers WHERE admin_id = ?", (boss,))["status"] == "revoked"
    assert rs.one("SELECT COUNT(*) AS n FROM reseller_members")["n"] == 0
    assert db.get_admin_lock("m2") is None  # the survivor is not left locked with no one to lift it
    assert rs.one("SELECT hashed_password, suspended_reason FROM admins WHERE id = ?", (m2,)) == {
        "hashed_password": "h", "suspended_reason": None,
    }


def test_metering_rechecks_membership_after_the_counter_snapshot(marz, monkeypatch):
    from backend.bot import reseller_metering

    boss = marz.make_reseller("boss", telegram_id=900)
    FakeMarzban.counters = {"http://p1.test": {"boss": 0, "late": 900 * GB}}

    async def concurrent_snapshot(admin_id):
        marz.make_member(admin_id, "late")
        return {}

    monkeypatch.setattr(reseller_metering, "snapshot", concurrent_snapshot)
    with pytest.raises(metering.MeteringError):
        run(metering.enable(boss, by=1, now=NOW))
    assert not metering.is_metered(boss)
