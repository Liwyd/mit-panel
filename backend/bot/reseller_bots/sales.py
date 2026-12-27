"""The bookkeeping of a reseller bot's NEW-panel sales. No Telegram in here.

A stranger (or a member who wants one more panel) picks a size, a login and a
password in the reseller's bot, pays card-to-card and sends the receipt; that
becomes a `reseller_sales` row that waits for the reseller. Approving it creates
the panel as the reseller's member through `reseller.create_member`, the same
call the web panel uses, so the volume lands in the reseller's ledger and is
invoiced to them later like any other grant.

The password the buyer chose lives in the row only while it is `pending`. It
is read once, by `claim`, in the very statement that takes the row out of
`pending`, and from then on exists only in memory until the panel has been
created: every other way out of `pending` (reject, fail) clears it too, so no
plaintext password is ever left behind in a closed row.

The states of a row:

    pending -> approving -> approved        the panel exists
                         -> failed          it could not be made; nothing granted
    pending -> rejected                     the reseller said no

`approving` is only the claim held while the panel is being created. `approve`
always moves the row on from it, whatever happens (try/finally).
"""

from __future__ import annotations

import logging
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone

from backend.bot import db, panel_client, reseller
from backend.bot.consumption_ledger import transaction
from backend.bot.reseller_bots.topups import Quote

logger = logging.getLogger(__name__)

PENDING = "pending"
APPROVING = "approving"
APPROVED = "approved"
REJECTED = "rejected"
FAILED = "failed"
# One person cannot bury the reseller's queue under purchases.
MAX_PENDING_PER_BUYER = 3

# Every column but `password`: a row read for display never carries the secret.
_COLUMNS = (
    "id, reseller_id, telegram_id, username, panel, gb, amount, code, occasion_percent, "
    "status, file_id, admin_id, error, created_at, reviewed_at"
)


class SaleError(Exception):
    """Refused; nothing changed. `code` picks the text the bot shows:
    not_found, already_reviewed, too_many or insufficient (a prepaid reseller
    without the balance for it: `missing_bytes` says how much is short)."""

    def __init__(self, code: str, message: str = "", *, missing_bytes: int | None = None):
        super().__init__(message or code)
        self.code = code
        self.missing_bytes = missing_bytes


class _Failure(Exception):
    """The panel could not be made. `code` is a ResellerError code or one of
    no_panel / taken / internal; `message` is the technical, English detail."""

    def __init__(self, code: str, message: str, *, missing_bytes: int | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.missing_bytes = missing_bytes


@dataclass
class Outcome:
    """What an approval came to. `status` is approved or failed."""

    status: str
    sale: dict
    member: dict | None = None
    panel: str | None = None
    code: str = ""
    error: str = ""
    # In memory only, for the message that hands the login to the buyer.
    password: str = field(default="", repr=False)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ------------------------------------------------------------------ the queue


def create(row: dict, telegram_id: int, username: str, password: str, q: Quote, file_id: str | None) -> int:
    """Queue a purchase. The pending cap is checked in the same transaction as
    the insert, so concurrent photos cannot slip past it."""
    with transaction() as conn:
        pending = conn.execute(
            "SELECT COUNT(*) AS n FROM reseller_sales "
            "WHERE reseller_id = ? AND telegram_id = ? AND status = 'pending'",
            (row["admin_id"], telegram_id),
        ).fetchone()["n"]
        if pending >= MAX_PENDING_PER_BUYER:
            raise SaleError("too_many")
        cur = conn.execute(
            "INSERT INTO reseller_sales (reseller_id, telegram_id, username, password, gb, amount, code, "
            "occasion_percent, status, file_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
            (row["admin_id"], telegram_id, username, password, q.gb, q.amount, q.code,
             q.occasion_percent, file_id, _now()),
        )
        return cur.lastrowid


def get(reseller_id: int, sale_id: int) -> dict | None:
    """A sale of THIS reseller (without its password), or None: another
    reseller's row and one that does not exist are the same answer."""
    with closing(db._connect()) as conn:
        found = conn.execute(
            f"SELECT {_COLUMNS} FROM reseller_sales WHERE id = ? AND reseller_id = ?",
            (sale_id, reseller_id),
        ).fetchone()
    return dict(found) if found else None


def list_pending(reseller_id: int, limit: int = 10) -> list[dict]:
    with closing(db._connect()) as conn:
        rows = conn.execute(
            f"SELECT {_COLUMNS} FROM reseller_sales "
            "WHERE reseller_id = ? AND status = 'pending' ORDER BY id LIMIT ?",
            (reseller_id, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def pending_count(reseller_id: int) -> int:
    with closing(db._connect()) as conn:
        return conn.execute(
            "SELECT COUNT(*) AS n FROM reseller_sales WHERE reseller_id = ? AND status = 'pending'",
            (reseller_id,),
        ).fetchone()["n"]


# ------------------------------------------------------------------ closing a row


def claim(reseller_id: int, sale_id: int) -> tuple[dict, str]:
    """Take a pending sale for approval: `pending -> approving`, password
    cleared from the row, in one transaction. Returns (sale, password).

    Raises SaleError("not_found") for a row that is not this reseller's and
    SaleError("already_reviewed") for one that is not pending (an approval
    already under way, a second tap, a rejected or closed sale). Whoever loses
    a race gets the second answer and never the password.

    A prepaid reseller is checked for the balance here, before the row leaves
    `pending` and before the password is cleared: too short a balance changes
    nothing, so the sale waits and can be approved again after a top-up."""
    with transaction() as conn:
        found = conn.execute(
            "SELECT * FROM reseller_sales WHERE id = ? AND reseller_id = ?", (sale_id, reseller_id)
        ).fetchone()
        if found is None:
            raise SaleError("not_found")
        if found["status"] != PENDING:
            raise SaleError("already_reviewed")
        try:
            reseller.check_balance(conn, reseller_id, int(float(found["gb"] or 0) * reseller.GB))
        except reseller.ResellerError as exc:
            raise SaleError("insufficient", exc.message, missing_bytes=exc.missing_bytes) from None
        done = conn.execute(
            "UPDATE reseller_sales SET status = 'approving', password = NULL "
            "WHERE id = ? AND reseller_id = ? AND status = 'pending'",
            (sale_id, reseller_id),
        )
        if done.rowcount != 1:
            raise SaleError("already_reviewed")
    sale = {key: found[key] for key in found.keys() if key != "password"}
    sale["status"] = APPROVING
    return sale, found["password"] or ""


def reject(reseller_id: int, sale_id: int) -> dict:
    """Close a pending sale as rejected and drop its password."""
    sale = get(reseller_id, sale_id)
    if sale is None:
        raise SaleError("not_found")
    with transaction() as conn:
        done = conn.execute(
            "UPDATE reseller_sales SET status = 'rejected', password = NULL, reviewed_at = ? "
            "WHERE id = ? AND reseller_id = ? AND status = 'pending'",
            (_now(), sale_id, reseller_id),
        )
        if done.rowcount != 1:
            raise SaleError("already_reviewed")
    return dict(sale, status=REJECTED)


def _close(reseller_id: int, sale: dict, status: str, panel: str | None, admin_id: int | None, error: str | None) -> bool:
    """`approving -> approved | failed`. Never raises: it runs in a `finally`."""
    try:
        with transaction() as conn:
            done = conn.execute(
                "UPDATE reseller_sales SET status = ?, panel = ?, admin_id = ?, error = ?, password = NULL, "
                "reviewed_at = ? WHERE id = ? AND reseller_id = ? AND status = 'approving'",
                (status, panel, admin_id, error, _now(), sale["id"], reseller_id),
            )
            if status == APPROVED and done.rowcount == 1 and sale.get("code"):
                conn.execute(
                    "UPDATE reseller_codes SET uses = uses + 1 WHERE reseller_id = ? AND code = ?",
                    (reseller_id, sale["code"]),
                )
        return done.rowcount == 1
    except Exception:
        logger.critical(
            "sale #%s of reseller %s ended as %s but the row could not be updated; it needs a look",
            sale.get("id"), reseller_id, status, exc_info=True,
        )
        return False


def _reopen_insufficient(reseller_id: int, sale_id: int, password: str) -> bool:
    """Restore a claimed sale when a concurrent grant spent its balance while
    the asynchronous username check was in flight. No panel call has started.
    """
    with transaction() as conn:
        done = conn.execute(
            "UPDATE reseller_sales SET status = 'pending', password = ?, error = NULL, reviewed_at = NULL "
            "WHERE id = ? AND reseller_id = ? AND status = 'approving'",
            (password, sale_id, reseller_id),
        )
        return done.rowcount == 1


# ------------------------------------------------------------------ approving


async def _provision(reseller_id: int, sale: dict, password: str) -> tuple[str, dict]:
    """Make the panel. Returns (panel name, the new member) or raises _Failure."""
    if reseller.get_active(reseller_id) is None:
        raise _Failure("not_found", "No such reseller")
    panels = reseller.allowed_panels(reseller_id)
    if not panels:
        raise _Failure("no_panel", "No panel is assigned to this reseller")
    panel = panels[0]
    # Free when the buyer chose it, but not necessarily still: someone else may
    # have taken it while the receipt waited. If the check itself fails, go on
    # as the main shop does; creating the panel then fails safely.
    try:
        taken = await panel_client.check_username_taken(sale["username"])
    except Exception:
        taken = False
    if taken:
        raise _Failure("taken", "That username is already taken")
    try:
        member = await reseller.create_member(
            reseller_id, username=sale["username"], password=password, panel=panel,
            gb=sale["gb"], telegram_id=sale["telegram_id"],
        )
    except reseller.ResellerError as exc:
        raise _Failure(exc.code, exc.message, missing_bytes=exc.missing_bytes) from exc
    if not member:
        raise _Failure("upstream", "The panel was created but could not be read back; contact support")
    return panel, member


async def approve(reseller_id: int, sale_id: int) -> Outcome:
    """Approve a sale: claim it, create the panel as the reseller's member and
    close the row. Idempotent and race-safe: only the call that wins `claim`
    creates anything, so a double tap creates one panel.

    Raises SaleError("not_found" | "already_reviewed") before doing anything.
    Otherwise it always returns an Outcome, and the row is never left in
    `approving`, whatever the panel did, even when the task is cancelled."""
    sale, password = claim(reseller_id, sale_id)
    status, panel, member = FAILED, None, None
    code, error = "internal", "The purchase was interrupted before it finished"
    missing_bytes = None
    leave_pending = False
    try:
        try:
            panel, member = await _provision(reseller_id, sale, password)
            status, code, error = APPROVED, "", ""
        except _Failure as exc:
            code, error = exc.code, exc.message
            if exc.code == "insufficient":
                missing_bytes = exc.missing_bytes
                leave_pending = _reopen_insufficient(reseller_id, sale_id, password)
        except Exception:
            logger.exception("sale #%s of reseller %s: creating the panel crashed", sale_id, reseller_id)
            code, error = "internal", "Unexpected error while creating the panel"
    finally:
        admin_id = member["admin_id"] if member else None
        if not leave_pending:
            _close(reseller_id, sale, status, panel, admin_id, f"{code}: {error}"[:500] if error else None)
    if leave_pending:
        raise SaleError("insufficient", error, missing_bytes=missing_bytes)
    sale = dict(sale, status=status, panel=panel, admin_id=admin_id)
    return Outcome(
        status=status, sale=sale, member=member, panel=panel, code=code, error=error,
        password=password if status == APPROVED else "",
    )
