"""One dispatcher per reseller bot, built fresh every time.

aiogram will not attach a Router to a second dispatcher, and a reseller's bot
must share nothing with the main bot or with another reseller's, so every
router, middleware, FSM storage and in-flight guard here is created per call.
`build_dispatcher` can be called any number of times (a restart after a crash
builds a new one) without touching module state.
"""

from __future__ import annotations

from aiogram import Dispatcher, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, Message

from backend.bot import texts
from backend.bot.reseller_bots import guest, keyboards, member, owner, purchase
from backend.bot.reseller_bots.common import Guard, brand
from backend.bot.reseller_bots.middleware import ResellerContext


def _fallback() -> Router:
    """Whatever no other handler wanted: point at the menu instead of staying silent."""
    router = Router(name="rb_fallback")

    @router.message(F.chat.type == "private")
    async def unknown(message: Message, state: FSMContext, reseller: dict, role: str) -> None:
        await message.answer(
            texts.RB_FALLBACK.format(brand=brand(reseller)), reply_markup=keyboards.menu_for(role)
        )

    @router.callback_query()
    async def stale_button(call: CallbackQuery) -> None:
        await call.answer()  # an old button: stop its spinner and do nothing

    return router


def build_routers() -> list[Router]:
    """A brand-new set of routers and the guard they share (one bot's own).

    Order matters where handlers overlap. The role routers come first, so that
    /start, Cancel and the menu labels leave any flow before the purchase
    router's free-text handlers can take them as answers; their one state-less
    catch (a stray photo) steps aside for a purchase's receipt. The purchase
    router follows, then the fallback."""
    guard = Guard()
    return [member.build(guard), owner.build(guard), guest.build(guard), purchase.build(guard), _fallback()]


def build_dispatcher(reseller_id: int) -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    context = ResellerContext(reseller_id)
    dp.message.outer_middleware(context)
    dp.callback_query.outer_middleware(context)
    for router in build_routers():
        dp.include_router(router)
    return dp
