"""Showing the card number for a card-to-card payment.

The instructions carry an inline «📋 کپی شماره کارت» button (Telegram's
copy_text button: one tap puts the digits on the clipboard). A message can hold
either an inline keyboard or a reply keyboard, so the receipt prompt that keeps
the «❌ انصراف» reply keyboard follows as a second short message.
"""

from __future__ import annotations

from aiogram.types import Message

from backend.bot import keyboards, texts


async def send_card_instructions(target: Message, text: str, card_number: str,
                                 *, receipt_prompt: bool = True) -> None:
    await target.answer(text, reply_markup=keyboards.copy_card_kb(card_number))
    if receipt_prompt:
        await target.answer(texts.CARD_RECEIPT_PROMPT, reply_markup=keyboards.cancel_kb())
