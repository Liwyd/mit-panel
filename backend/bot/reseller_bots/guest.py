"""A reseller bot's guest side: anyone who is neither the reseller nor the owner
of one of their panels.

A guest can buy a new panel (the purchase flow, `purchase.build`) and reach the
reseller's support, nothing else. `build` returns a brand-new Router every call;
every handler sits behind `HasRole("guest")`. Whatever a guest sends that no
handler recognises ends in the factory's fallback, which shows the guest menu.
"""

from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.filters import CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from backend.bot import texts
from backend.bot.reseller_bots import delivery, keyboards
from backend.bot.reseller_bots.common import Guard, brand, esc
from backend.bot.reseller_bots.member import support_contact
from backend.bot.reseller_bots.middleware import HasRole
from backend.bot.reseller_bots.states import Buy


def build(guard: Guard) -> Router:
    router = Router(name="rb_guest")
    router.message.filter(HasRole("guest"))
    router.callback_query.filter(HasRole("guest"))

    def menu():
        return keyboards.guest_menu_kb()

    @router.message(CommandStart())
    async def start(message: Message, state: FSMContext, bot: Bot, reseller: dict) -> None:
        await state.clear()
        await message.answer(
            texts.RB_WELCOME_GUEST.format(name=esc(message.from_user.full_name), brand=brand(reseller)),
            reply_markup=menu(),
        )
        await delivery.notify_first_start(bot, reseller, message.from_user)  # never raises

    @router.message(F.text == texts.BTN_CANCEL)
    async def cancel(message: Message, state: FSMContext) -> None:
        await state.clear()
        await message.answer(texts.RB_CANCELLED, reply_markup=menu())

    @router.message(F.text == texts.BTN_RB_SUPPORT)
    async def support(message: Message, state: FSMContext, reseller: dict) -> None:
        await state.clear()
        contact = support_contact(reseller)
        if contact is None:
            await message.answer(texts.RB_SUPPORT_NONE.format(brand=brand(reseller)), reply_markup=menu())
            return
        await message.answer(
            texts.RB_SUPPORT_TEXT.format(brand=brand(reseller), contact=contact, user_id=message.from_user.id),
            reply_markup=menu(),
        )

    # Not while a purchase awaits its receipt: that photo is the purchase router's.
    @router.message(F.photo, ~StateFilter(Buy.receipt))
    async def stray_photo(message: Message) -> None:
        if message.media_group_id:
            return  # the rest of an album whose first photo was already filed
        await message.answer(texts.RB_BUY_STRAY_PHOTO, reply_markup=menu())

    return router
