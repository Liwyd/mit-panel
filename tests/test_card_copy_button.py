"""The card number comes with a one-tap «📋 کپی شماره کارت» button."""

import asyncio

import pytest

from backend.bot import card_payment, keyboards, texts


def _button(markup):
    (row,) = markup.inline_keyboard
    (button,) = row
    return button


@pytest.mark.parametrize("raw, digits", [
    ("6037997512345678", "6037997512345678"),
    ("6037-9975-1234-5678", "6037997512345678"),
    ("6037 9975 1234 5678", "6037997512345678"),
])
def test_copy_button_copies_digits_only(raw, digits):
    button = _button(keyboards.copy_card_kb(raw))
    assert button.text == texts.BTN_COPY_CARD
    assert button.copy_text.text == digits
    assert button.callback_data is None and button.url is None


def test_copy_button_keeps_non_numeric_values_as_is():
    assert _button(keyboards.copy_card_kb(" IR12ABC ")).copy_text.text == "12"
    assert _button(keyboards.copy_card_kb("abc")).copy_text.text == "abc"


@pytest.mark.parametrize("name", [
    "CARD_PAYMENT_INSTRUCTIONS", "WALLET_CHARGE_INSTRUCTIONS", "INVOICE_PAYMENT_INSTRUCTIONS",
    "DEBT_PAYMENT_INSTRUCTIONS", "BF_CARD_INSTRUCTIONS",
])
def test_receipt_prompt_is_not_repeated_in_the_instructions(name):
    text = getattr(texts, name)
    assert "{card_number}" in text
    assert "رسید" not in text  # moved to CARD_RECEIPT_PROMPT, which carries the cancel keyboard


class FakeMessage:
    def __init__(self):
        self.sent = []

    async def answer(self, text, reply_markup=None, **kwargs):
        self.sent.append((text, reply_markup))


def test_instructions_then_receipt_prompt_with_cancel_keyboard():
    msg = FakeMessage()
    asyncio.run(card_payment.send_card_instructions(msg, "pay to <code>6037</code>", "6037"))
    (first_text, first_kb), (second_text, second_kb) = msg.sent
    assert first_text == "pay to <code>6037</code>"
    assert _button(first_kb).copy_text.text == "6037"
    assert second_text == texts.CARD_RECEIPT_PROMPT
    assert second_kb == keyboards.cancel_kb()
