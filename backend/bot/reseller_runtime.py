"""Start, stop or restart one reseller's own top-up bot.

Phase 3 of the reseller tier puts the real runtime here: one supervised
`Bot` + `Dispatcher` per reseller whose row has `bot_enabled` and a token.
Everything that changes a reseller's bot — promoting them, replacing the token,
revoking them — already calls `apply`, so Phase 3 only has to fill this in.
Until then it deliberately does nothing.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


async def apply(reseller_id: int) -> None:
    """Bring the running bot for `reseller_id` in line with its database row.

    Safe to call at any time and any number of times; a reseller with no bot
    (or no row at all) is simply "nothing should be running".
    """
    logger.debug("reseller bot runtime: apply(%s) is a no-op until Phase 3", reseller_id)
