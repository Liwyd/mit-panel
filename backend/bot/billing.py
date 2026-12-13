"""Money movement between a person's wallet and their panels' weekly debts."""

from __future__ import annotations

from backend.bot import black_friday, db


def apply_wallet_to_debts(
    telegram_id: int, skip_usernames: set[str] | None = None
) -> list[dict]:
    """Pay down this person's outstanding debts from their wallet, oldest panel
    first, spending only what the wallet actually holds.

    `skip_usernames` leaves those panels' debts alone entirely — the weekly
    settlement passes the observer set so a frozen panel's debt is neither
    drained nor partially settled behind the superadmin's back.

    Returns one entry per debt touched: {username, paid, remaining}.
    """
    results: list[dict] = []
    # Read once per run, so one drain cannot straddle the event's end.
    event_running = black_friday.is_active_for(telegram_id)
    for debt in db.list_outstanding_debts():
        if debt["telegram_id"] != telegram_id:
            continue
        if skip_usernames and debt["username"] in skip_usernames:
            continue
        if db.get_wallet_balance(telegram_id) <= 0:
            break
        # During the event a debt owed at more than the event rate is cleared at
        # the event rate; every other debt (and every run outside the event)
        # drains exactly as it always has.
        if event_running and black_friday.has_debt_saving(debt["username"]):
            entry = black_friday.drain_wallet_into_debt(telegram_id, debt)
            if entry:
                results.append(entry)
            continue
        entry = db.drain_wallet_into_weekly_debt(telegram_id, debt["username"])
        if entry:
            results.append(entry)
    return results
