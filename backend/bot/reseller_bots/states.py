"""FSM states of a reseller's bot. Their own groups: the storage is per
dispatcher anyway, and sharing none with the main bot keeps it obvious."""

from aiogram.fsm.state import State, StatesGroup


class TopUp(StatesGroup):
    amount = State()
    code = State()
    receipt = State()


class Password(StatesGroup):
    current = State()
    new = State()


class GrantGb(StatesGroup):
    amount = State()


class EditSetting(StatesGroup):
    value = State()


class AddCode(StatesGroup):
    code = State()
    percent = State()



class Buy(StatesGroup):
    """A guest or member buying a NEW panel."""

    gb = State()
    code = State()
    username = State()
    password = State()
    receipt = State()


class RejectSale(StatesGroup):
    reason = State()
