"""A reseller's own top-up bot.

Every reseller with a bot token gets one `Bot` + `Dispatcher` (see
backend/bot/reseller_runtime.py). Everything in this package is built per
dispatcher by a factory (`factory.build_dispatcher`): aiogram refuses to attach
one Router to two dispatchers, and a reseller's bot must not share a router,
a middleware or any in-flight state with the main bot or another reseller's.

Deliberately NOT here, and never imported from here: the main bot's router
modules (backend/bot/routers/*), the force-join gate, the shop, the wallet,
weekly credit and the Black Friday purchase flow. The pieces that are reused
are plain functions: panel_client, card_payment.send_card_instructions, the
reseller domain module and the keyboard builders.
"""
