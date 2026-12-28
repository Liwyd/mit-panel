"""User-facing strings (formal Persian)."""

START_LINKED = (
    "با سلام {name} عزیز 👋\n"
    "به ربات مدیریت پنل خوش آمدید.\n\n"
    "برای مشاهده‌ی پنل‌ها و موجودی هرکدام، «🗄 پنل‌های من» را انتخاب نمایید."
)
BALANCE_TEXT = "📊 موجودی حجم شما: {remaining_gb:.2f} / {initial_gb:.2f} گیگابایت (باقی‌مانده / کل اعتبار)"
START_UNLINKED = (
    "🛒 به فروشگاه MIT Panel خوش آمدید!\n\n"
    "برای خرید پنل VPN روی دکمه «درخواست پنل» کلیک کنید.\n"
    "برای مشاهده پنل‌های خود روی «پنل‌های من» کلیک کنید."
)
NOT_LINKED_RETRY = "⚠️ آیدی تلگرام شما هنوز در پنل ثبت نشده است. لطفاً همان پیام ابتدایی ربات را برای پشتیبانی فوروارد نمایید."
PANEL_UNREACHABLE = "⚠️ در حال حاضر ارتباط با پنل برقرار نشد. لطفاً چند دقیقه دیگر تلاش نمایید."

USERNAME_NO_SPACE = (
    "⚠️ نام کاربری پنل نمی‌تواند شامل فاصله باشد. "
    "لطفاً نام کاربری را بدون فاصله وارد کنید."
)
USERNAME_INVALID = (
    "⚠️ این نام کاربری قابل قبول نیست.\n"
    "نام کاربری فقط می‌تواند شامل حروف انگلیسی، عدد و <code>_ . -</code> باشد، "
    "بین ۳ تا ۵۰ کاراکتر و با حرف یا عدد شروع شود (بدون @ و فاصله)."
)

BTN_CANCEL = "❌ انصراف"
CANCELLED = "🚫 عملیات لغو شد."

BTN_TOPUP = "💳 شارژ حجم"
BTN_BALANCE = "📊 موجودی من"
BTN_CREATE_PANEL = "➕ ساخت پنل جدید"
CREATE_PANEL_SOON = "⏳ این امکان به‌زودی فعال خواهد شد."
BTN_CHANGE_PASSWORD = "🔑 تغییر رمز پنل"
ASK_CURRENT_PASSWORD = "🔒 برای تغییر رمز، ابتدا رمز عبور فعلی پنل خود را وارد نمایید:"
ASK_NEW_PASSWORD = "🔑 اکنون رمز عبور جدید را وارد نمایید:"
INVALID_PASSWORD = "⚠️ رمز عبور نمی‌تواند خالی باشد. لطفاً یک رمز عبور معتبر ارسال نمایید."
CURRENT_PASSWORD_WRONG = "🚫 رمز عبور فعلی نادرست است. عملیات لغو شد."
PASSWORD_CHANGE_FAILED = "⚠️ تغییر رمز ناموفق بود: {error}"
PASSWORD_APPLIED_ADMIN = "✅ رمز عبور پنل «{username}» با موفقیت تغییر کرد."
PASSWORD_CHANGE_NOTIFY_SUPERADMIN = (
    "🔑 ادمین «{username}» (آیدی عددی: {telegram_id}) رمز عبور پنل خود را تغییر داد.\n"
    "رمز جدید: <code>{new_password}</code>"
)

BTN_MESSAGE_USER = "✉️ پیام به کاربر"
ASK_MESSAGE_TEXT = "✉️ لطفاً متن پیامی که مایل به ارسال آن هستید را بنویسید:"
MESSAGE_SENT = "✅ پیام با موفقیت ارسال شد."
MESSAGE_FAILED = "⚠️ ارسال پیام ناموفق بود. احتمالاً کاربر ربات را مسدود کرده است."
INCOMING_MESSAGE_PREFIX = "📩 پیام از پشتیبانی:\n\n"

NEW_START_NOTIFICATION_LINKED = (
    "👤 کاربری ربات را استارت کرد\n"
    "نام: {full_name}\n"
    "یوزرنیم: {username}\n"
    "آیدی عددی: <code>{telegram_id}</code>\n"
    "وضعیت: متصل به ادمین «{admin_username}» ✅"
)
NEW_START_NOTIFICATION_UNLINKED = (
    "👤 کاربر جدیدی ربات را استارت کرد\n"
    "نام: {full_name}\n"
    "یوزرنیم: {username}\n"
    "آیدی عددی: <code>{telegram_id}</code>\n"
    "وضعیت: متصل نشده ⚠️"
)
NEW_START_NOT_JOINED_YET = "\n📢 هنوز عضو کانال نشده است."

SUPERADMIN_WELCOME = (
    "با سلام سوپرادمین محترم 👋\n"
    "با استارت هر کاربر جدید، یا ثبت درخواست شارژ/تغییر رمز، پیامی برای شما ارسال خواهد شد "
    "و می‌توانید مستقیماً از همان پیام نسبت به تأیید، رد یا ارسال پیام اقدام نمایید.\n\n"
    "درخواست‌های شارژ در انتظار بررسی و تنظیمات ربات نیز از دکمه‌های زیر در دسترس است."
)
BTN_PENDING_REQUESTS = "📋 درخواست‌های در انتظار"
NO_PENDING_REQUESTS = "ℹ️ در حال حاضر درخواست شارژ در انتظاری وجود ندارد."

FORCE_JOIN_TEXT = "📢 برای استفاده از ربات، ابتدا در کانال زیر عضو شوید و سپس «✅ عضو شدم» را بزنید."
FORCE_JOIN_CONFIRMED = "✅ عضویت شما تأیید شد."
BTN_TOGGLE_FORCE_JOIN = "🔀 روشن/خاموش‌کردن جوین اجباری"
BTN_SET_FORCE_JOIN_CHANNEL = "📢 تنظیم کانال جوین اجباری"
ASK_FORCE_JOIN_CHANNEL = "📢 لطفاً آیدی کانال را وارد نمایید (مثال: @channelusername):"
INVALID_CHANNEL = "⚠️ آیدی کانال معتبر نیست؛ باید با @ شروع شود."
FORCE_JOIN_CHANNEL_SET = "✅ کانال جوین اجباری با موفقیت روی {channel} تنظیم شد."
FORCE_JOIN_NO_CHANNEL_YET = "⚠️ ابتدا باید یک کانال برای جوین اجباری تنظیم نمایید."
FORCE_JOIN_BOT_NOT_ADMIN = (
    "⚠️ ربات در کانال {channel} دسترسی لازم را ندارد، بنابراین عضویت "
    "کاربران قابل بررسی نیست و همه بدون محدودیت وارد می‌شوند.\n\n"
    "لطفاً ربات را در آن کانال ادمین کنید و دوباره تلاش نمایید.\n"
    "علت: {error}"
)
FORCE_JOIN_CHECK_OK = "✅ دسترسی ربات به کانال {channel} بررسی و تأیید شد."
FORCE_JOIN_ENABLED_ON = "جوین اجباری فعال شد ✅"
FORCE_JOIN_ENABLED_OFF = "جوین اجباری غیرفعال شد 🚫"

BTN_SET_PRICE = "💰 تنظیم قیمت هر گیگابایت"
ASK_PRICE_PER_GB = "💰 لطفاً قیمت هر گیگابایت را به تومان وارد نمایید:"
INVALID_PRICE = "⚠️ عدد وارد شده معتبر نیست."
PRICE_SET_CONFIRM = "✅ قیمت هر گیگابایت با موفقیت روی {price:,} تومان تنظیم شد."

BTN_SET_CARD = "💳 تنظیم شماره کارت"
ASK_CARD_NUMBER = "💳 لطفاً شماره کارت جدید را وارد نمایید:"
INVALID_CARD_NUMBER = "⚠️ شماره کارت نمی‌تواند خالی باشد."
CARD_SET_CONFIRM = "✅ شماره کارت با موفقیت به‌روزرسانی شد."

BTN_SYNC_TELEGRAM_IDS = "🔄 همگام‌سازی آیدی از مرزبان"
SYNC_RUNNING = "⏳ در حال دریافت اطلاعات از مرزبان..."
SYNC_RESULT_NONE = "ℹ️ هیچ ادمین جدیدی برای همگام‌سازی پیدا نشد (یا آیدی‌ها از قبل ثبت شده، یا تو مرزبان هم خالی‌اند)."
SYNC_RESULT_HEADER = "✅ {count} ادمین به‌روزرسانی شد:\n\n"
SYNC_RESULT_LINE = "• {username} ← <code>{telegram_id}</code>\n"
SYNC_FAILED = "⚠️ همگام‌سازی با خطا مواجه شد: {error}"

ASK_AMOUNT_GB = "📊 لطفاً میزان حجم موردنیاز خود را به گیگابایت وارد نمایید:"
TOPUP_PRESETS = [500, 1000, 2000, 5000]
BTN_TOPUP_CUSTOM = "✏️ حجم دلخواه"
ASK_AMOUNT_GB_CHOICE = "📊 لطفاً میزان حجم موردنیاز خود را انتخاب نمایید:"
ASK_AMOUNT_GB_CUSTOM = "📊 حجم موردنظر را به گیگابایت وارد کنید:"
BELOW_MIN_GB = "⚠️ حداقل حجم قابل خرید {min_gb:g} گیگابایت است."
ABOVE_MAX_GB = "⚠️ حداکثر حجم قابل خرید {max_gb:g} گیگابایت است."
INVALID_AMOUNT_GB = "⚠️ عدد وارد شده معتبر نیست."
PRICE_NOT_SET = "⚠️ قیمت‌گذاری هنوز توسط پشتیبانی تنظیم نشده است. لطفاً بعداً تلاش نمایید یا با پشتیبانی تماس بگیرید."

INVOICE_TEXT = (
    "🧾 فاکتور شارژ حجم:\n\n"
    "مقدار: {gb:g} گیگابایت\n"
    "مبلغ قابل پرداخت: {price:,} تومان\n\n"
    "برای ادامه، پرداخت را انتخاب نمایید."
)
BTN_PAY = "💳 پرداخت"
PAYMENT_METHODS_TEXT = "💳 لطفاً روش پرداخت را انتخاب نمایید:"
PAYMENT_PROCESSING = "⏳ در حال پردازش درخواست قبلی…"
BTN_PAY_CARD = "💳 کارت به کارت"
BTN_COPY_CARD = "📋 کپی شماره کارت"
CARD_RECEIPT_PROMPT = "📸 پس از واریز، تصویر رسید را ارسال نمایید."
CARD_NOT_CONFIGURED = "⚠️ شماره کارت هنوز توسط پشتیبانی تنظیم نشده است. لطفاً با پشتیبانی تماس بگیرید."
CARD_PAYMENT_INSTRUCTIONS = (
    "💳 لطفاً مبلغ {price:,} تومان را به شماره کارت زیر واریز نمایید:\n\n"
    "<code>{card_number}</code>"
)

BTN_PAY_DELAYED = "🗓 پرداخت با تاخیر"
WEEKLY_NOT_ENABLED = "🚫 این امکان برای شما فعال نیست!"
WEEKLY_TOPUP_SUCCESS = (
    "✅ {added_gb:g} گیگابایت به پنل «{username}» اضافه شد.\n"
    "📊 موجودی جدید: {new_gb:.2f} گیگابایت\n\n"
    "🗓 مبلغ {price:,} تومان به حساب این هفته‌ی شما اضافه شد.\n"
    "💳 بدهی فعلی: {debt:,} تومان"
)
WEEKLY_TOPUP_FAILED = "⚠️ ثبت شارژ ناموفق بود: {error}"
WEEKLY_REMINDER = (
    "🗓 یادآوری تسویه‌ی هفتگی\n\n"
    "▪️ پنل: {username}\n"
    "💰 مبلغ قابل پرداخت: {amount:,} تومان\n\n"
    "لطفاً تا پایان هفته نسبت به تسویه اقدام نمایید."
)
OVERDUE_REMINDER = (
    "⚠️ بدهی تسویه‌نشده\n\n"
    "▪️ پنل: {username}\n"
    "💰 مبلغ: {amount:,} تومان\n"
    "📅 {days} روز از موعد پرداخت گذشته است.\n\n"
    "لطفاً در اسرع وقت نسبت به تسویه اقدام نمایید.\n"
    "⚠️ در صورت عدم تسویه ظرف ۱۲ ساعت، دسترسی پنل شما موقتاً غیرفعال می‌شود."
)
ACCESS_LOCKED_ADMIN = (
    "🔒 دسترسی پنل شما به دلیل وجود فاکتور یا بدهی تسویه‌نشده، موقتاً غیرفعال شد.\n"
    "پس از تسویه‌ی کامل، دسترسی به‌صورت خودکار بازیابی می‌شود."
)
ACCESS_UNLOCKED_ADMIN = "✅ دسترسی پنل شما بازیابی شد."
ACCESS_LOCKED_SUPERADMIN = "🔒 دسترسی پنل «{username}» به دلیل {reason} قفل شد."
BTN_FINANCIAL_UNLOCK = "🔓 باز کردن قفل مالی"
FINANCIAL_UNLOCK_DONE = "✅ قفل مالی پنل «{username}» باز شد."
FINANCIAL_UNLOCK_STALE = "این قفل دیگر فعال نیست یا این اعلان قدیمی است."
FINANCIAL_UNLOCK_DENIED = "این عملیات فقط برای سوپرادمین‌ها مجاز است."
ACCESS_UNLOCKED_SUPERADMIN = "🔓 دسترسی پنل «{username}» پس از تسویه بازیابی شد."
RB_FINANCIAL_LOCKED = "🔒 به‌دلیل قفل مالی نماینده، ثبت یا تأیید خرید در این ربات موقتاً متوقف است. برای پیگیری با پشتیبانی تماس بگیرید."
BTN_UNLOCK_ADMIN = "🔓 باز کردن قفل پنل"
ASK_UNLOCK_ADMIN = "🔓 نام پنل (ادمین) را برای باز کردن قفل وارد کنید:"
UNLOCK_ADMIN_DONE = (
    "✅ قفل پنل «{username}» باز شد و رمز قبلی بازگردانده شد.\n"
    "🛡 تا تسویه‌ی کامل فاکتورهای سررسیدشده و بدهی‌ها، قفل خودکار دوباره اعمال نمی‌شود."
)
UNLOCK_ADMIN_NONE = "ℹ️ برای پنل «{username}» قفل فعالی ثبت نشده است."
UNLOCK_ADMIN_FAILED = "⚠️ باز کردن قفل انجام نشد؛ لطفاً دوباره تلاش کنید."
BTN_PAY_DEBT = "💳 پرداخت"
DEBT_PAYMENT_INSTRUCTIONS = (
    "💳 لطفاً مبلغ {amount:,} تومان را به شماره کارت زیر واریز نمایید:\n\n"
    "<code>{card_number}</code>"
)
NO_DEBT = "✅ در حال حاضر بدهی‌ای ثبت نشده است."
SETTLEMENT_SUBMITTED = "⏳ رسید تسویه ثبت شد. پس از بررسی، بدهی شما تسویه خواهد شد."
SETTLEMENT_APPROVED_ADMIN = "✅ تسویه‌ی شما تأیید شد. بدهی پنل «{username}» صفر شد."
SETTLEMENT_PARTIAL_ADMIN = (
    "✅ پرداخت {paid:,} تومان برای پنل «{username}» ثبت شد.\n"
    "💰 باقی‌مانده‌ی بدهی: {remaining:,} تومان"
)
SETTLEMENT_APPROVED_WITH_CREDIT = (
    "✅ تسویه‌ی شما تأیید شد. بدهی پنل «{username}» صفر شد.\n"
    "💼 مبلغ اضافه ({excess:,} تومان) به کیف پول شما افزوده شد. موجودی: {balance:,} تومان"
)

# --- consumption mode ---
CONSUMPTION_LEDGER_DESCRIPTION = (
    "فاکتور هفتگی پنل {username} ({stamp})\n"
    "حجم تخصیص‌یافته: {allocated:.2f} گیگابایت\n"
    "اعتبار اعمال‌شده: {discount:.2f} گیگابایت\n"
    "حجم قابل پرداخت: {payable:.2f} گیگابایت"
)
CONSUMPTION_LEDGER_NOTICE = (
    "📊 <b>فاکتور پرداخت مصرفی هفتگی</b>\n\n"
    "{description}\n"
    "💰 مبلغ قابل پرداخت: <b>{amount:,} تومان</b>\n"
    "⏳ مهلت پرداخت: {due}\n\n"
    "برای پرداخت، از منوی «🧾 فاکتورهای من» اقدام نمایید."
)
CONSUMPTION_SYNC_DEFERRED = "⚠️ همگام‌سازی یا صدور فاکتور مصرفی پنل <b>{username}</b> به تعویق افتاد."
CONSUMPTION_ESTIMATED_RETURNS = (
    "ℹ️ پنل <b>{username}</b> — حجم بازگشتی {count} کاربر از آخرین مصرف ثبت‌شده محاسبه شد."
)
CONSUMPTION_GRANT_DEFERRED = "⚠️ ثبت شارژ مصرفی ممکن نشد. کمی بعد دوباره تلاش کنید."
CONSUMPTION_ORDINARY_DEFICIT = "▫️ پنل <b>{username}</b> — فاکتور کسری موجودی #{id} صادر شد."
CONSUMPTION_INVOICE_SUPERADMIN = (
    "📊 فاکتور مصرف هفتگی صادر شد\n\n"
    "▪️ پنل: {username}\n"
    "👤 آیدی عددی: {telegram_id}\n"
    "📊 حجم قابل پرداخت: {consumed_gb:.2f} گیگابایت\n"
    "💰 مبلغ: {amount:,} تومان"
)

BTN_TOGGLE_DELAYED = "🗓 فعال/غیرفعال‌کردن پرداخت با تاخیر"
BTN_TOGGLE_CONSUMPTION = "📊 فعال/غیرفعال‌کردن پرداخت مصرفی"
ASK_PAYMENT_MODE_USERNAME = "🗓 نام کاربری پنلی که می‌خواهید وضعیت پرداخت آن تغییر کند را وارد نمایید:"
DELAYED_ENABLED_ON = "✅ پرداخت با تاخیر برای پنل «{username}» فعال شد."
DELAYED_ENABLED_OFF = "🚫 پرداخت با تاخیر برای پنل «{username}» غیرفعال شد."
CONSUMPTION_ENABLED_ON = "✅ پرداخت مصرفی برای پنل «{username}» فعال شد."
CONSUMPTION_ENABLED_OFF = "🚫 پرداخت مصرفی برای پنل «{username}» غیرفعال شد."
CONSUMPTION_NOT_ALLOWED = (
    "🚫 این پنل روی حالت پرداخت مصرفی است. "
    "از «📊 پرداخت مصرفی هفتگی» استفاده نمایید."
)
BTN_PAY_CONSUMPTION = "📊 پرداخت مصرفی هفتگی"
CONSUMPTION_PAY_NOT_ENABLED = "🚫 پرداخت مصرفی هفتگی برای این پنل فعال نیست!"
CONSUMPTION_TOPUP_SUCCESS = (
    "✅ {added_gb:g} گیگابایت به پنل «{username}» اضافه شد.\n"
    "📊 موجودی جدید: {new_gb:.2f} گیگابایت\n\n"
    "📊 ابتدا حجم عادی پنل مصرف می‌شود. جمعه، فقط حجم تخصیص‌یافته از اعتبار مصرفی "
    "پس از کسر حجم‌های برگشتی واجد شرایط محاسبه می‌شود."
)
CONSUMPTION_TOPUP_NOTIFY_SUPERADMIN = (
    "📊 شارژ حجم (پرداخت مصرفی هفتگی)\n\n"
    "▪️ پنل: {username}\n"
    "👤 آیدی عددی: {telegram_id}\n"
    "📊 حجم: {added_gb:g} گیگابایت\n"
    "🗓 صورتحساب در تسویه پایان هفته"
)
WEEKLY_USED_NOTIFY_SUPERADMIN = (
    "🗓 خرید اعتباری (پرداخت با تاخیر)\n\n"
    "▪️ پنل: {username}\n"
    "👤 آیدی عددی: {telegram_id}\n"
    "📊 حجم: {added_gb:g} گیگابایت\n"
    "💰 مبلغ: {price:,} تومان\n"
    "💳 مجموع بدهی: {debt:,} تومان"
)
WEEKLY_SETTLEMENT_LIST_HEADER = "🗓 تسویه‌ی هفتگی — وضعیت بدهی‌ها:\n\n"
WEEKLY_SETTLEMENT_LINE = "▫️ <b>{username}</b> — {amount:,} تومان{note}\n"
WEEKLY_SETTLEMENT_PAID_NOTE = " (از کیف پول تسویه شد ✅)"
WEEKLY_SETTLEMENT_NONE = "🗓 تسویه‌ی هفتگی: هیچ بدهی‌ای برای این هفته ثبت نشده است."
WEEKLY_WALLET_SETTLED = (
    "✅ بدهی هفتگی پنل «{username}» به مبلغ {paid:,} تومان از کیف پول شما تسویه شد.\n"
    "💼 موجودی کیف پول: {balance:,} تومان"
)
WEEKLY_WALLET_PARTIAL = (
    "🗓 زمان تسویه‌ی هفتگی رسید.\n\n"
    "▪️ پنل: {username}\n"
    "💼 از کیف پول کسر شد: {paid:,} تومان\n"
    "💰 باقی‌مانده جهت پرداخت: {remaining:,} تومان\n\n"
    "⚠️ در صورت عدم تسویه‌ی باقی‌مانده ظرف ۱۲ ساعت، دسترسی پنل شما موقتاً غیرفعال می‌شود."
)

BTN_WALLET = "💼 کیف پول"
BTN_PAY_WALLET = "💼 پرداخت از کیف پول"
WALLET_BALANCE = "💼 موجودی کیف پول شما: {balance:,} تومان"
BTN_CHARGE_WALLET = "➕ شارژ کیف پول"
ASK_WALLET_AMOUNT = "➕ مبلغ موردنظر برای شارژ کیف پول را انتخاب نمایید:"
ASK_WALLET_CUSTOM_AMOUNT = "➕ مبلغ را به تومان وارد کنید:"
BTN_WALLET_CUSTOM = "✏️ مبلغ دلخواه"
WALLET_PRESETS = [1_000_000, 2_000_000, 5_000_000, 10_000_000]
INVALID_WALLET_AMOUNT = "⚠️ مبلغ وارد شده معتبر نیست."
WALLET_CHARGE_INSTRUCTIONS = (
    "💳 لطفاً مبلغ {amount:,} تومان را به شماره کارت زیر واریز نمایید:\n\n"
    "<code>{card_number}</code>"
)
WALLET_CHARGE_SUBMITTED = "⏳ رسید شارژ کیف پول ثبت شد و پس از بررسی اعمال خواهد شد."
WALLET_DEPOSIT_APPROVED = (
    "✅ واریز کیف پول شما به مبلغ {amount:,} تومان تأیید شد.\n"
    "💼 موجودی جدید: {balance:,} تومان"
)
WALLET_CHARGED_ADMIN = (
    "✅ {amount:,} تومان اعتبار توسط مدیر به کیف پول شما اضافه شد.\n"
    "این افزایش اعتبار، واریز نقدی محسوب نمی‌شود.\n"
    "💼 موجودی جدید: {balance:,} تومان"
)
WALLET_INSUFFICIENT = (
    "⚠️ موجودی کیف پول کافی نیست.\n"
    "💰 مبلغ فاکتور: {price:,} تومان\n"
    "💼 موجودی شما: {balance:,} تومان"
)
WALLET_PAID_SUCCESS = (
    "✅ {added_gb:g} گیگابایت به پنل «{username}» اضافه شد.\n"
    "📊 موجودی جدید پنل: {new_gb:.2f} گیگابایت\n"
    "💼 موجودی کیف پول: {balance:,} تومان"
)
BTN_GRANT_WALLET = "💼 شارژ کیف پول کاربر"
ASK_GRANT_WALLET_ID = "💼 آیدی عددی کاربری که می‌خواهید کیف پولش شارژ شود را وارد نمایید:"
ASK_GRANT_WALLET_AMOUNT = "💼 چه مبلغی (تومان) به کیف پول این کاربر اضافه شود؟"
GRANT_WALLET_SUCCESS = (
    "✅ {amount:,} تومان اعتبار توسط مدیر به کیف پول کاربر {telegram_id} اضافه شد.\n"
    "این افزایش اعتبار، واریز نقدی محسوب نمی‌شود.\n💼 موجودی جدید: {balance:,} تومان"
)

BTN_DEBTS = "💰 بدهی‌ها"

ASK_RECEIPT = "🧾 لطفاً تصویر رسید واریز را ارسال نمایید."
NOT_A_PHOTO = "⚠️ فایل ارسالی تصویر نیست. لطفاً تصویر رسید را ارسال نمایید."

REQUEST_SUBMITTED = "⏳ درخواست شارژ شما ثبت شد. به‌زودی رسید شما بررسی خواهد شد."
REQUEST_APPROVED_ADMIN = (
    "✅ درخواست شارژ حجم شما تأیید شد.\n"
    "{added_gb:g} گیگابایت به حساب شما اضافه شد.\n"
    "موجودی جدید: {new_balance_gb:.2f} گیگابایت"
)
REQUEST_REJECTED_ADMIN = "❌ درخواست شارژ حجم شما رد شد."
REQUEST_REJECTED_ADMIN_WITH_REASON = "❌ درخواست شارژ حجم شما رد شد.\nعلت: {reason}"
ASK_REJECT_REASON = "📝 لطفاً علت رد درخواست را بنویسید (یا «-» در صورت عدم نیاز به توضیح):"

ALREADY_HANDLED = "ℹ️ این درخواست قبلاً بررسی شده است."
NOT_FOUND = "⚠️ درخواست یافت نشد."
APPROVED_TOAST = "تأیید شد ✅"
REJECTED_TOAST = "رد شد ❌"
PANEL_ERROR_TOAST = "⚠️ خطا در اتصال به پنل. درخواست به حالت در انتظار بازگشت."

BTN_MY_PANELS = "🗄 پنل‌های من"
NO_PANELS = "ℹ️ هیچ پنلی به حساب شما متصل نیست."
PANEL_ACTIVATION = (
    "🗄 هنوز پنلی به حساب شما متصل نیست.\n\n"
    "برای خرید پنل روی «درخواست پنل» کلیک کنید."
)
PANELS_LIST_HEADER = "▪️ پنل‌های شما:\n\n"
PANEL_LINE = (
    "▫️ <b>پنل {panel_number} — {username}</b>\n"
    "   👤 نام کاربری: <code>{username}</code>\n"
    "   🔑 رمز عبور: <code>{password}</code>\n"
    "{note_line}"
    "{balance_line}"
    "   {expiry_line}\n"
)
PANEL_BALANCE_LINE = "   📊 موجودی: {remaining_gb:.2f} / {initial_gb:.2f} گیگابایت\n"
PANEL_METERED_LINE = (
    "   ⚡ مصرفی — مصرف از {since}: {used_gb:.2f} گیگ\n"
    "   📈 این هفته (هنوز فاکتور نشده): {week_gb:.2f} گیگ{prepaid}\n"
)
PANEL_METERED_PREPAID = " · پیش‌خرید باقی‌مانده: {prepaid_gb:.2f} گیگ"
PANEL_EXPIRY_LINE = "📅 انقضا: {expiry}"
PANEL_NO_EXPIRY = "📅 بدون تاریخ انقضا"
PANEL_NOTE_LINE = "   📝 یادداشت: {note}\n"
ASK_PANEL_NOTE = "یادداشت کوتاه پنل {username} را وارد کنید (حداکثر ۱۶۰ نویسه؛ خالی برای پاک‌کردن):"
PANEL_NOTE_TOO_LONG = "یادداشت باید حداکثر ۱۶۰ نویسه باشد."
PANEL_NOTE_SAVED = "✅ یادداشت پنل ذخیره شد."
REFERRAL_PANELS_HEADER = "\n\n🎁 پنل‌های رفرال:\n\n"
REFERRAL_PANEL_LINE = (
    "▫️ <b>{username}</b> (🎁 رفرال)\n"
    "   📊 موجودی: {remaining_gb:.2f} / {initial_gb:.2f} گیگابایت\n"
    "   🔗 کد: {code}\n"
    "   👤 خریدار: {buyer_id}\n"
)
CHOOSE_PANEL = "▪️ لطفاً پنل موردنظر را انتخاب نمایید:"

WARN_100 = (
    "⚠️ حجم پنل «{username}» رو به اتمام است.\n"
    "📊 باقی‌مانده: {remaining_gb:.2f} گیگابایت\n\n"
    "برای جلوگیری از قطعی، پنل خود را شارژ نمایید."
)
WARN_50 = (
    "⚠️ حجم پنل «{username}» کمتر از ۵۰ گیگابایت است.\n"
    "📊 باقی‌مانده: {remaining_gb:.2f} گیگابایت\n\n"
    "لطفاً نسبت به شارژ پنل اقدام نمایید."
)
WARN_20 = (
    "⚠️ حجم پنل «{username}» کمتر از ۲۰ گیگابایت است!\n"
    "📊 باقی‌مانده: {remaining_gb:.2f} گیگابایت\n\n"
    "در صورت عدم شارژ، به‌زودی امکان ساخت کاربر جدید را نخواهید داشت."
)
WARN_EMPTY = (
    "🚫 حجم پنل «{username}» به پایان رسید.\n\n"
    "برای ادامه‌ی سرویس‌دهی، لطفاً پنل خود را شارژ نمایید."
)
BTN_TOPUP_THIS_PANEL = "💳 شارژ پنل"

BTN_FORECAST = "📈 پیش‌بینی مصرف"
FORECAST_TITLE = "📈 پیش بینی مصرف شما:\n\n"
FORECAST_BODY = (
    "▪️ پنل: <b>{username}</b>\n"
    "📊 مصرف {span_days} روز اخیر: {used_gb:.2f} گیگابایت\n"
    "📉 میانگین مصرف روزانه: {daily_gb:.2f} گیگابایت\n"
    "💾 موجودی فعلی: {remaining_gb:.2f} گیگابایت\n\n"
    "⏳ با این روند، حجم شما تا حدود <b>{days_left} روز</b> دیگر به پایان می‌رسد."
)
FORECAST_NO_DATA = (
    "▪️ پنل: <b>{username}</b>\n"
    "💾 موجودی فعلی: {remaining_gb:.2f} گیگابایت\n\n"
    "ℹ️ هنوز داده‌ی کافی برای پیش‌بینی جمع نشده است. از فردا در دسترس خواهد بود."
)
FORECAST_NO_USAGE = (
    "▪️ پنل: <b>{username}</b>\n"
    "💾 موجودی فعلی: {remaining_gb:.2f} گیگابایت\n\n"
    "✅ در روزهای اخیر مصرفی ثبت نشده است."
)
FORECAST_NO_PANELS = "ℹ️ پنلی برای پیش‌بینی مصرف یافت نشد."
BTN_FORECAST_SUBSCRIBE = "🔔 دریافت روزانهٔ پیش‌بینی"
BTN_FORECAST_UNSUBSCRIBE = "🔕 توقف ارسال روزانه"
FORECAST_SUBSCRIPTION_OFF = (
    "🔕 ارسال روزانهٔ پیش‌بینی مصرف برای شما <b>خاموش</b> است.\n"
    "اگر می‌خواهید هر روز این پیام را دریافت کنید، دکمهٔ زیر را بزنید."
)
FORECAST_SUBSCRIPTION_ON = (
    "🔔 ارسال روزانهٔ پیش‌بینی مصرف برای شما <b>روشن</b> است.\n"
    "برای توقف آن، دکمهٔ زیر را بزنید."
)
FORECAST_SUBSCRIBED_TOAST = "✅ پیش‌بینی مصرف هر روز برایتان ارسال می‌شود."
FORECAST_UNSUBSCRIBED_TOAST = "✅ ارسال روزانهٔ پیش‌بینی مصرف متوقف شد."

BTN_ALL_PANELS = "🗄 همه پنل‌ها"
ALL_PANELS_HEADER = "📋 لیست کامل پنل‌ها ({count} مورد):\n\n"
ADMIN_PANEL_LINE = (
    "▫️ <b>{username}</b>{status}\n"
    "   📊 {remaining_gb:.2f} / {initial_gb:.2f} گیگابایت\n"
    "   👤 آیدی: {telegram_id}\n"
)
PANEL_INACTIVE_MARK = " (غیرفعال 🚫)"
BTN_GRANT_TRAFFIC = "➕ افزودن حجم"
ASK_GRANT_USERNAME = "➕ نام کاربری پنلی که می‌خواهید شارژ شود را وارد نمایید:"
ASK_GRANT_AMOUNT = "➕ چند گیگابایت به پنل «{username}» اضافه شود؟"
GRANT_SUCCESS = (
    "✅ {added_gb:g} گیگابایت به پنل «{username}» اضافه شد.\n"
    "📊 موجودی جدید: {new_gb:.2f} گیگابایت"
)
GRANT_FAILED = "⚠️ افزودن حجم ناموفق بود: {error}"
GRANT_NOTIFY_ADMIN = (
    "✨ حجم پنل «{username}» توسط پشتیبانی افزایش یافت.\n"
    "➕ {added_gb:g} گیگابایت اضافه شد.\n"
    "📊 موجودی جدید: {new_gb:.2f} گیگابایت"
)

# The cooperation form is gone, but the label stays: Telegram keeps an old
# reply keyboard on the user's screen until a new one replaces it, and
# `ALL_MENU_TEXTS` needs the retired label so a tap falls through the waiting
# FSM handlers instead of being read as free text for that state.
BTN_PARTNERSHIP = "🤝 ثبت درخواست همکاری"

BTN_SEARCH_USER = "🔍 جستجوی کاربر"
ASK_SEARCH_QUERY = "🔍 آیدی عددی تلگرام، یوزرنیم تلگرام یا نام کاربری پنل را وارد نمایید:"
USER_NOT_FOUND = "⚠️ کاربری با این مشخصات یافت نشد."
USER_PROFILE = (
    "👤 <b>{name}</b>\n"
    "🆔 آیدی عددی: <code>{telegram_id}</code>\n"
    "📎 یوزرنیم: {mention}\n"
    "💼 موجودی کیف پول: {wallet:,} تومان\n"
    "💳 جمع بدهی: {debt:,} تومان\n"
)
USER_PROFILE_PANELS = "\n▪️ پنل‌ها:\n{panels}"
USER_PROFILE_PANEL_LINE = "   • <b>{username}</b> — {remaining_gb:.2f} / {initial_gb:.2f} گیگابایت\n"
USER_PROFILE_NO_PANELS = "\n▪️ پنلی متصل نیست.\n"
USER_PROFILE_DEBTS = "\n💰 بدهی‌ها:\n{debts}"
USER_PROFILE_DEBT_LINE = "   • {username}: {amount:,} تومان\n"
USER_PROFILE_NO_DEBTS = "\n✅ بدهی ندارد.\n"
USER_PROFILE_INVOICES = "\n🧾 فاکتورهای باز:\n{invoices}"
USER_PROFILE_INVOICE_LINE = "   • #{id} — {amount:,} تومان ({description})\n"
USER_PROFILE_NO_INVOICES = "\n✅ فاکتور بازی ندارد.\n"
USER_PROFILE_HISTORY = "\n📜 آخرین تراکنش‌ها:\n{history}"
USER_PROFILE_HISTORY_LINE = "   • {kind} — {amount:,} تومان — {status} ({date})\n"
USER_PROFILE_NO_HISTORY = "\n📜 تراکنشی ثبت نشده.\n"

BTN_DEDUCT_WALLET = "➖ کسر از کیف پول"
BTN_INVOICE_FOR_USER = "🧾 صدور فاکتور"
BTN_DELETE_INVOICE = "🗑 حذف فاکتور"
ASK_DEDUCT_AMOUNT = "➖ چه مبلغی (تومان) از کیف پول این کاربر کسر شود؟"
DEDUCT_SUCCESS = "✅ {amount:,} تومان کسر شد.\n💼 موجودی جدید: {balance:,} تومان"
# The chooser now lists weekly credit alongside invoices, so both are "a debt".
CHOOSE_INVOICE_TO_DELETE = "🗑 کدام بدهی حذف شود؟"

# --- removing a bill by hand ---
BTN_DELETE_CUSTOMER_BILL = "🗑 حذف بدهی"
BTN_DELETE_BILL_INVOICE = "🗑 حذف · #{id}"
BTN_DELETE_BILL_WEEKLY = "🗑 حذف · {username}"
CONFIRM_DELETE_BILL_INVOICE = (
    "🗑 حذف فاکتور #{id} به مبلغ {amount:,} تومان\n\n"
    "این فاکتور از بدهی‌های مشتری حذف می‌شود و قابل بازگشت نیست. مطمئن هستید؟"
)
CONFIRM_DELETE_BILL_WEEKLY = (
    "🗑 حذف بدهی هفتگی پنل «{username}» به مبلغ {amount:,} تومان\n\n"
    "این بدهی صفر می‌شود و قابل بازگشت نیست. مطمئن هستید؟"
)
BILL_DELETED_INVOICE = "✅ فاکتور #{id} حذف شد."
BILL_DELETED_WEEKLY = "✅ بدهی هفتگی پنل «{username}» صفر شد."
BILL_DELETE_FAILED = "⚠️ حذف ممکن نبود (شاید همین حالا تسویه شده باشد)."
# Told to the customer, so the last word they have isn't a reminder saying they owe.
BILL_WRITTEN_OFF_INVOICE_CUSTOMER = (
    "✅ فاکتور #{id} از سوی مدیریت لغو شد و پرداختی بابت آن لازم نیست."
)
BILL_WRITTEN_OFF_WEEKLY_CUSTOMER = (
    "✅ بدهی هفتگی پنل «{username}» از سوی مدیریت صفر شد و بدهی‌ای بابت آن ندارید."
)
BILL_NOTICE_NOT_DELIVERED = "⚠️ پیام به مشتری تحویل نشد (احتمالاً ربات را مسدود کرده است)."

# --- recording a payment by hand ---
# For money that reached the superadmin outside the bot (cash, a transfer
# without a receipt, or paid by the superadmin themselves). Unlike a write-off
# it counts as money in, and the customer is told their bill is settled.
BTN_MARK_PAID = "✅ ثبت پرداخت"
CHOOSE_BILL_TO_MARK_PAID = "✅ پرداخت کدام بدهی ثبت شود؟"
BTN_MARK_PAID_INVOICE = "✅ پرداخت · #{id}"
BTN_MARK_PAID_WEEKLY = "✅ پرداخت · {username}"
BTN_CONFIRM_MARK_PAID = "✅ بله، پرداخت شده"
CONFIRM_MARK_PAID_INVOICE = (
    "✅ ثبت پرداخت فاکتور #{id} به مبلغ {amount:,} تومان\n\n"
    "فاکتور پرداخت‌شده ثبت می‌شود و به مشتری اطلاع داده می‌شود. مطمئن هستید؟"
)
CONFIRM_MARK_PAID_WEEKLY = (
    "✅ ثبت پرداخت بدهی هفتگی پنل «{username}» به مبلغ {amount:,} تومان\n\n"
    "بدهی تسویه‌شده ثبت می‌شود و به مشتری اطلاع داده می‌شود. مطمئن هستید؟"
)
BILL_MARKED_PAID_INVOICE = "✅ پرداخت فاکتور #{id} ثبت شد."
BILL_MARKED_PAID_WEEKLY = (
    "✅ پرداخت بدهی هفتگی پنل «{username}» ({amount:,} تومان) ثبت شد."
)
BILL_MARKED_PAID_WEEKLY_CUSTOMER = (
    "✅ بدهی هفتگی پنل «{username}» به مبلغ {amount:,} تومان تسویه شد. سپاس از پرداخت شما."
)
MARK_PAID_CANCELLED = "↩️ ثبت پرداخت لغو شد."

KIND_LABELS = {
    "topup": "شارژ حجم",
    "wallet": "شارژ کیف پول",
    "settlement": "تسویه هفتگی",
    "invoice": "پرداخت فاکتور",
    "bf_topup": "بلک‌فرایدی: شارژ حجم",
    "bf_settlement": "بلک‌فرایدی: تسویه",
}
STATUS_LABELS = {
    "pending": "در انتظار ⏳",
    "approved": "تأیید ✅",
    "rejected": "رد ❌",
}

BTN_NEW_INVOICE = "🧾 صدور فاکتور"
ASK_INVOICE_TARGET = "🧾 آیدی عددی تلگرام شخصی که فاکتور برایش صادر می‌شود را وارد نمایید:"
ASK_INVOICE_KIND = (
    "نوع فاکتور را انتخاب کنید. برای بدهی هفتگی ثبت‌شده، از مسیر تسویه بدهی استفاده کنید."
)
BTN_INVOICE_DELIVERED_TRAFFIC = "📦 فروش ترافیک"
BTN_INVOICE_NONTRAFFIC = "🧾 خدمت بدون حجم ترافیک"
BTN_INVOICE_EXISTING_DEBT = "💳 دریافت بدهی هفتگی ثبت‌شده"
ASK_INVOICE_AMOUNT = "💰 مبلغ فاکتور را به تومان وارد نمایید:"
ASK_INVOICE_SOLD_GB = (
    "📦 حجم فروخته‌شده را به گیگابایت وارد کنید. تحویل می‌تواند بعداً انجام شود."
)
ASK_INVOICE_DESCRIPTION = "📝 توضیحات فاکتور را بنویسید (بابت چه خدماتی است؟):"
ASK_INVOICE_DUE = "⏳ مهلت پرداخت را انتخاب نمایید:"
DUE_IMMEDIATE = "⚡️ فوری"
DUE_TODAY = "🕐 تا پایان امروز"
DUE_3_DAYS = "📅 ۳ روز"
DUE_1_WEEK = "📅 یک هفته"
DUE_NONE = "♾ بدون مهلت"
INVOICE_CREATED = (
    "✅ فاکتور #{id} صادر شد.\n\n"
    "👤 آیدی عددی: {telegram_id}\n"
    "💰 مبلغ: {amount:,} تومان\n"
    "📌 نوع: {kind}\n"
    "📦 حجم ترافیک فروخته‌شده: {sold_gb} گیگابایت\n"
    "⚠️ صدور یا پرداخت این فاکتور حجم جدیدی به پنل اضافه نمی‌کند.\n"
    "⏳ مهلت: {due}\n\n"
    "فاکتور برای ایشان ارسال شد."
)
INVOICE_DEBT_COLLECTION_GUIDE = (
    "برای دریافت بدهی هفتگیِ قبلاً ثبت‌شده، فاکتور تازه نسازید؛ آن مبلغ قبلاً در فروش شناسایی شده است.\n"
    "از «فاکتورها و بدهی‌ها» کارت بدهی پنل را باز کنید و «پرداخت شد» را بزنید، "
    "یا از مسیر تسویه بدهی مشتری اقدام کنید."
)
INVOICE_NO_MATCHING_GRANT = "⚠️ حجم قابل اتصال تغییر کرده است. لطفاً فاکتور را دوباره بررسی کنید."
ASK_INVOICE_GRANT_SOURCE = (
    "📦 حجم قابل اتصال از هدیه‌های قبلی، به ترتیب ثبت\n{lines}\n"
    "اتصال پیشنهادی: {linked:g} گیگابایت از {sold:g} گیگابایت\n"
    "باقی حجم برای تحویل بعدی ثبت می‌شود. اتصال را تأیید کنید یا بدون اتصال صادر کنید."
)
BTN_INVOICE_LINK_GRANTS = "✅ اتصال حجم پیشنهادی و صدور"
BTN_INVOICE_NO_GRANTS = "🧾 صدور بدون اتصال"
ASK_INVOICE_SELECT_GRANT = (
    "📦 هدیه‌های قابل اتصال را انتخاب کنید. از {sold:g} گیگابایت، {linked:g} گیگابایت انتخاب شده است.\n"
    "باقی حجم برای تحویل بعدی ثبت می‌شود."
)
GRANT_SOURCE_LINE = "• #{id} · {date} · {available:g} گیگابایت"
GRANT_SOURCE_SELECTED_LINE = "• #{id} · {date} · {available:g} گیگابایت (اتصال {take:g})"
GRANT_SELECTION_LINE = "• #{id} · اتصال {gb:g} گیگابایت"
BTN_INVOICE_CONFIRM_GRANTS = "✅ صدور با انتخاب‌ها"
BTN_NEXT_GRANTS = "صفحهٔ بعد ➡️"
GRANT_ALLOCATION_LINE = "• #{id} · {gb:g} گیگابایت"
MORE_GRANTS = "… و {count} ردیف دیگر"
INVOICE_PANEL_REQUIRED = "⚠️ برای فروش ترافیک ابتدا باید پنل به این آیدی متصل باشد."
STALE_ACTION = "این دکمه دیگر فعال نیست."
INVOICE_CREATE_FAILED = "⚠️ ثبت فاکتور ناموفق بود. لطفاً دوباره تلاش کنید."
ASK_GRANT_ALLOCATION = (
    "📦 فاکتورهای دارای حجم تحویل‌نشده برای این پنل\n{lines}\n"
    "از {amount:g} گیگابایت، {linked:g} گیگابایت به ترتیب فاکتورها وصل شود؟ "
    "باقی به‌عنوان هدیه ثبت می‌شود."
)
BTN_GRANT_ALLOCATE = "✅ اتصال به فاکتورها و افزودن"
BTN_GRANT_GIFT = "🎁 افزودن به‌عنوان هدیه"
GRANT_ALLOCATED = "✅ حجم به این فاکتورها وصل شد:\n{lines}"
INVOICE_KIND_DELIVERED_TRAFFIC = "فروش ترافیک"
INVOICE_KIND_NONTRAFFIC = "خدمت بدون حجم ترافیک"
INVOICE_CREATE_NOT_DELIVERED = "⚠️ فاکتور ثبت شد اما ارسال آن به کاربر ناموفق بود (احتمالاً ربات را استارت نکرده)."
INVOICE_FOR_CUSTOMER = (
    "🧾 فاکتور جدید #{id}\n\n"
    "💰 مبلغ قابل پرداخت: {amount:,} تومان\n"
    "{volume_line}"
    "📝 بابت: {description}\n"
    "⏳ مهلت پرداخت: {due}\n\n"
    "برای پرداخت، دکمه‌ی زیر را بزنید."
)
INVOICE_VOLUME_DELIVERED_LINE = (
    "📦 حجم فروخته‌شده: {sold_gb} گیگابایت (با صدور یا پرداخت، حجم تازه‌ای اضافه نمی‌شود)\n"
)
INVOICE_VOLUME_NONE_LINE = "📦 این فاکتور فروش ترافیک ندارد.\n"
INVOICE_VOLUME_USAGE_LINE = "📊 مصرف واقعی این هفته: {gb:.2f} گیگابایت\n"
INVOICE_REMINDER = (
    "⚠️ یادآوری فاکتور پرداخت‌نشده #{id}\n\n"
    "💰 مبلغ: {amount:,} تومان\n"
    "📝 بابت: {description}\n"
    "⏳ مهلت: {due}\n\n"
    "لطفاً در اسرع وقت نسبت به پرداخت اقدام نمایید."
)
BTN_PAY_INVOICE = "💳 پرداخت فاکتور"
INVOICE_PAYMENT_INSTRUCTIONS = (
    "💳 لطفاً مبلغ {amount:,} تومان را به شماره کارت زیر واریز نمایید:\n\n"
    "<code>{card_number}</code>"
)
INVOICE_RECEIPT_SUBMITTED = "⏳ رسید فاکتور ثبت شد. پس از بررسی، فاکتور تسویه خواهد شد."
# The superadmin receipt caption for a paid invoice. The payer's @username and
# the panel the invoice bills sit next to the numeric ID so the reviewer knows
# at a glance whose money settles which sub-admin account. Both parts are
# optional: a Telegram account need not have a username, and hand-raised and
# maintenance invoices name no panel.
INVOICE_RECEIPT_CAPTION = (
    "🧾 رسید فاکتور #{invoice_id} (درخواست #{request_id})\n"
    "👤 آیدی عددی: {telegram_id}{username_part}{panel_part}\n"
    "💰 مبلغ: {amount:,} تومان"
)
INVOICE_RECEIPT_USERNAME_PART = " (@{username})"
INVOICE_RECEIPT_PANEL_PART = " — برای پنل {panel}"
INVOICE_PAID_CUSTOMER = "✅ فاکتور #{id} تسویه شد. سپاس از پرداخت شما."
INVOICE_ALREADY_PAID = "ℹ️ این فاکتور قبلاً تسویه شده است."
INVOICE_NOT_FOUND = "⚠️ فاکتور یافت نشد."

BTN_INVOICES = "🧾 فاکتورهای باز"
NO_INVOICES = "✅ هیچ فاکتور پرداخت‌نشده‌ای وجود ندارد."
BTN_MY_INVOICES = "🧾 فاکتورهای من"
NO_MY_INVOICES = "✅ فاکتور پرداخت‌نشده‌ای ندارید."

BTN_CREATE_ADMIN = "🆕 ساخت پنل جدید (ادمین)"
ASK_NEW_ADMIN_USERNAME = "🆕 نام کاربری پنل جدید را وارد نمایید:\n(فقط حروف انگلیسی، عدد و <code>_ . -</code>، بین ۳ تا ۵۰ کاراکتر، شروع با حرف یا عدد)"
ASK_NEW_ADMIN_PASSWORD = "🔑 رمز عبور پنل جدید را وارد نمایید:\n(۸ تا ۱۰۰ کاراکتر، ترکیب حروف انگلیسی و عدد، بدون فاصله)"
ASK_NEW_ADMIN_PANEL = "▪️ پنل مرزبان مقصد را انتخاب نمایید:"
ASK_NEW_ADMIN_TRAFFIC = "📊 حجم اولیه را به گیگابایت وارد نمایید (۰ برای بدون حجم):"
ASK_NEW_ADMIN_EXPIRY = "📅 مدت اعتبار را به روز وارد نمایید (یا «-» برای بدون انقضا):"
ASK_NEW_ADMIN_TELEGRAM = "👤 آیدی عددی تلگرام کاربر را وارد نمایید (یا «-» برای خالی):"
CREATING_ADMIN = "⏳ در حال ساخت پنل..."
NO_MARZBAN_PANELS = "⚠️ هیچ پنل مرزبانی در سیستم ثبت نشده است."
CREATE_ADMIN_SUCCESS = (
    "✅ پنل جدید با موفقیت ساخته شد.\n\n"
    "👤 نام کاربری: <code>{username}</code>\n"
    "🔑 رمز عبور: <code>{password}</code>\n"
    "📊 حجم اولیه: {traffic_gb:g} گیگابایت\n"
    "📅 انقضا: {expiry}"
)
PANEL_CHOICE_EXPIRED = "⚠️ این فهرست منقضی شده است؛ لطفاً مجدداً از ابتدا اقدام نمایید."
CREATE_ADMIN_FAILED = "⚠️ ساخت پنل ناموفق بود: {error}"

# ------------------------------------------- building a mit-seller bot
#
# A bot is installed on the mit-seller server (a different machine from the
# panel's), so all the panel can do is ask it over HTTP and wait. The reseller
# gets the panel here and the bot separately — that is deliberate: the panel
# link is for them, the bot's management code is for the superadmin to hand
# over however they normally do.
BTN_CREATE_BOT_FOR_ADMIN = "🤖 ساخت ربات برای ساب‌ادمین"
BTN_REQUEST_BOT = "📨 درخواست ربات تلگرامی"
BTN_BOT_REQUESTS = "🤖 درخواست‌های ربات"
BTN_MAKE_BOT = "🤖 بله، ربات بساز"
BTN_SKIP_BOT = "❌ نه، فعلاً نه"

ASK_WANT_BOT = (
    "✅ پنل <b>{username}</b> ساخته شد.\n\n"
    "آیا برای همین ساب‌ادمین یک ربات تلگرامی هم بسازم؟"
)
ASK_WANT_BOT_EXISTING = (
    "🤖 برای ساب‌ادمین <b>{username}</b> ربات تلگرامی بسازم؟\n\n"
    "لینک ربات و توکن آن را باید خودتان از @BotFather بسازید."
)
BOT_NOT_CONFIGURED = (
    "⚠️ سرور mit-seller در تنظیمات پنل ثبت نشده است؛ ساخت ربات از اینجا ممکن نیست."
)
NO_ADMINS_FOR_BOT = "⚠️ هیچ ساب‌ادمین فعالی وجود ندارد."
ASK_PICK_ADMIN_FOR_BOT = "👤 ساب‌ادمین را انتخاب کنید:"
ASK_ADMIN_TELEGRAM_ID = (
    "🆔 ساب‌ادمین <b>{username}</b> شناسه‌ی تلگرامی ثبت ندارد.\n"
    "آیدی عددی تلگرام او را بفرستید تا ربات به نام او ساخته شود:"
)
ASK_ADMIN_TELEGRAM_ID_BAD = (
    "⚠️ این آیدی عددی نیست؛ یک عدد بفرستید (مثلاً 6900787101)."
)
ASK_PICK_BOT_REQUEST = "📨 درخواست‌های باز ربات را انتخاب کنید:"
BOT_REGISTERED_AS = "🔗 ربات به‌صورت خودکار به‌ {assigned_to} داده شد."
ASK_BOT_TOKEN = (
    "🤖 توکن ربات را از <b>@BotFather</b> بگیرید و همین‌جا بفرستید:"
)
ASK_BOT_TOKEN_BAD = (
    "⚠️ این توکن BotFather نیست.\n"
    "شکل آن <code>123456789:AAH...یک‌سری حروف...</code> است."
)
ASK_BOT_SECRET = (
    "🔐 کد مدیریت پنل ربات را بفرستید.\n"
    "همین کد بعداً داخل ربات، برای باز کردن بخش «مدیریت پنل‌ها»، وارد می‌شود؛ "
    "پس خودتان آن را تعیین کنید.\n"
    "بین ۸ تا ۱۲۸ کاراکتر از حروف انگلیسی، ارقام و <code>. _ - @ % + = : , /</code> "
    "(بدون فاصله):"
)
ASK_BOT_SECRET_BAD = (
    "⚠️ این کد پذیرفته نشد: بین ۸ تا ۱۲۸ کاراکتر از حروف انگلیسی، ارقام و "
    "<code>. _ - @ % + = : , /</code>، بدون فاصله."
)
ASK_BOT_PANEL_PASSWORD = (
    "🔑 رمز ورود <b>{username}</b> به همین پنل با رمز مرزبانش یکی نیست.\n"
    "برای اینکه ربات بتواند مستقیم به پنل خودش وصل شود، رمز پنل او را بفرستید:"
)
ASK_BOT_PANEL_PASSWORD_BAD = (
    "⚠️ این رمز هم در پنل قبول نشد.\n"
    "یک بار دیگر بفرستید، یا با «لغو» بگذارید ربات بدون پنل ساخته شود."
)
ASK_BOT_DOMAIN = (
    "🔗 دامنه‌ی ربات را بفرستید.\n"
    "رکورد A آن باید از قبل به سرور ربات‌ها اشاره کرده باشد:"
)
ASK_BOT_DOMAIN_BAD = "⚠️ این یک دامنه‌ی معتبر نیست."
BOT_NO_DNS = "⚠️ دامنه <b>{domain}</b> به سرور ربات‌ها اشاره نمی‌کند؛ اول رکورد A را درست کنید."
BOT_INSTALLING = "⏳ در حال ساخت ربات… چند دقیقه طول می‌کشد."
BOT_INSTALL_FAILED = "⚠️ ساخت ربات ناموفق بود:\n{error}"
BOT_NO_PANEL_PASSWORD = (
    "⚠️ ساب‌ادمین <b>{username}</b> رمز مرزبان ندارد، پس پنل ربات ساخته نشد. "
    "ابتدا رمز مرزبان او را ثبت کنید."
)
BOT_DONE_SUPERADMIN = (
    "✅ ربات <b>@{bot_username}</b> ساخته شد.\n\n"
    "🔗 لینک ربات: {bot_link}\n"
    "🏠 نشانی: <code>{url}</code>\n"
    "🔢 شماره روی سرور: {n}\n"
    "👤 ادمین اصلی ربات: <code>{admin_id}</code>\n\n"
    "🔑 <b>کد مدیریت پنل ربات:</b>\n<code>{mit_secret}</code>\n\n"
    "کلیدها (فقط برای اتصال به این پنل):\n"
    "• owner: <code>{owner_key}</code>\n"
    "• manager: <code>{manager_key}</code>\n\n"
    "📦 پنل و ربات جداگانه تحویل داده شد."
)
# No management code here, deliberately: the code opens the bot's panel
# section and belongs to the superadmin — they hand it over themselves, the
# panel never does (production leak, 2026-11).
BOT_DONE_ADMIN = (
    "🤖 ربات تلگرامی شما آماده شد.\n\n"
    "🔗 لینک ربات: {bot_link}\n"
    "👤 نام کاربری: <code>{bot_username}</code>\n\n"
    "وارد ربات شوید و /start را بزنید."
)
BOT_REGISTER_FAILED = (
    "⚠️ ربات ساخته شد اما به این پنل وصل نشد. "
    "بعداً از «اتصال ربات‌ها» دوباره تلاش کنید."
)
BOT_SKIPPED = "✅ باشه. بعداً از «ساخت ربات برای ساب‌ادمین» می‌توانید ربات بسازید."
BOT_PANEL_FAILED = "⚠️ پنل داخل ربات ساخته نشد: {error}"
BOT_MIT_PANEL_ADDED = (
    "🔗 پنل «{name}» داخل ربات ساخته شد: پنل خودِ <b>{username}</b> و مرزبان او."
)
BOT_PLAIN_PANEL_ADDED = "🔗 پنل مرزبان «{name}» داخل ربات ساخته شد: <b>{username}</b>."
BOT_MIT_PANEL_FAILED = "⚠️ پنل «{name}» داخل ربات ساخته نشد: {error}"
BOT_PRODUCTS_BOUND = "🛒 {count} سرویس ربات به همین پنل وصل شد."
BOT_PRODUCTS_BIND_FAILED = "⚠️ اتصال سرویس‌های پیش‌فرض به پنل «{name}» ناموفق بود؛ لطفاً از تنظیمات ربات بررسی کنید."
BOT_PANEL_CREDENTIALS_MISSING = "⚠️ پنل شماره {panel_number} ({username}) به دلیل نبود اطلاعات مرزبان اضافه نشد."
BOT_PANEL_FAILED_NUMBERED = "⚠️ افزودن پنل شماره {panel_number} ناموفق بود: {error}"
BOT_ADMIN_ADDED = "👥 <code>{admin_id}</code> هم به‌عنوان ادمین ربات اضافه شد."
BOT_ADMIN_FAILED = "⚠️ ادمین دوم ربات اضافه نشد: {error}"

# A buyer asking for a bot of their own. The panel only records the request and
# tells the superadmin — the token and the domain are the superadmin's to
# supply, because the bot runs on infrastructure they control.
BOT_REQUEST_RECEIVED = (
    "📨 درخواست ربات تلگرامی شما ثبت شد.\n"
    "به‌محض بررسی، ربات برای شما ساخته می‌شود."
)
BOT_REQUEST_PENDING = "⚠️ شما هم‌اکنون یک درخواست ربات باز دارید."
BOT_REQUEST_AS_SUPERADMIN = (
    "از «ساخت ربات برای ساب‌ادمین» استفاده کنید؛ اینجا برای خودتان ربات ساخته نمی‌شود."
)
BOT_REQUEST_REVIEW = (
    "📨 <b>درخواست ربات تلگرامی</b>\n\n"
    "از: {name}\n"
    "آیدی: <code>{telegram_id}</code>\n\n"
    "برای ساخت ربات، از «ساخت ربات برای ساب‌ادمین» استفاده کنید "
    "و در پایان آیدی عددی بالا را به‌عنوان ادمین ربات وارد کنید."
)
NO_BOT_REQUESTS = "✅ درخواست ربات بازی وجود ندارد."
NO_BOT_REQUEST = "⚠️ این درخواست دیگر باز نیست."

BTN_ADD_PANEL = "➕ افزودن پنل مرزبان"
ASK_PANEL_NAME = "📝 نام پنل را وارد نمایید:"
ASK_PANEL_URL = "🔗 آدرس پنل مرزبان را وارد نمایید (مثال: https://panel.example.com):"
ASK_PANEL_ADMIN_USER = "👤 نام کاربری ادمین sudo مرزبان را وارد نمایید:"
ASK_PANEL_ADMIN_PASS = "🔑 رمز عبور ادمین sudo مرزبان را وارد نمایید:"
CREATING_PANEL = "⏳ در حال اتصال به پنل..."
PANEL_CREATED_OK = "✅ پنل <b>{name}</b> با موفقیت ثبت شد."
PANEL_CREATED_FAIL = "⚠️ ثبت پنل ناموفق بود: {error}"

BTN_SET_ADMIN_PRICE = "💰 تنظیم قیمت ویژه ادمین"
ASK_ADMIN_FOR_PRICE = "💰 نام کاربری ادمین را وارد نمایید:"
ASK_ADMIN_PRICE_VALUE = "💰 قیمت هر گیگابایت برای {admin} (تومان):\n(برای حذف قیمت ویژه عدد 0 را وارد کنید)"
ADMIN_PRICE_SET = "✅ قیمت ویژه {admin} روی {price:,} تومان تنظیم شد."
ADMIN_PRICE_CLEARED = "✅ قیمت ویژه {admin} حذف شد (از قیمت گلوبال پیروی می‌کند)."
ADMIN_NOT_FOUND = "⚠️ ادمینی با نام <b>{admin}</b> یافت نشد."
ADMIN_PRICES_LIST = "💰 قیمت‌های ویژه ادمین‌ها:\n\n{lines}"
ADMIN_PRICES_NONE = "ℹ️ هیچ قیمت ویژه‌ای تعریف نشده است."
ADMIN_PRICE_LINE = "• {admin}: {price:,} تومان/گیگ"
BTN_LIST_ADMIN_PRICE = "📋 لیست قیمت‌های ویژه"
BTN_CLEAR_ADMIN_PRICE = "🗑 حذف قیمت ویژه"

BTN_MARK_OBSERVER = "👁 ثبت ناظر (بدون فاکتور)"
BTN_UNMARK_OBSERVER = "👁 حذف ناظر"
BTN_LIST_OBSERVERS = "📋 لیست ناظران"
ASK_OBSERVER_USERNAME = "👁 نام کاربری ساب‌ادمین موردنظر را وارد نمایید:"
OBSERVER_MARKED = (
    "✅ <b>{admin}</b> به عنوان ناظر ثبت شد.\n"
    "برای او فاکتور خودکار صادر نمی‌شود، بدهی‌اش شارژ نمی‌شود و یادآوری دریافت نمی‌کند."
)
OBSERVER_CLEAN_INVOICES = "🗑 {count} فاکتور در انتظار لغو شد."
OBSERVER_CLEAN_DEBT = "🗑 بدهی {amount:,} تومان صفر شد."
OBSERVER_ALREADY_MARKED = "ℹ️ <b>{admin}</b> هم‌اکنون ناظر است."
OBSERVER_UNMARKED = (
    "✅ <b>{admin}</b> دیگر ناظر نیست؛ صدور فاکتور خودکار از سر گرفته می‌شود "
    "و مصرف انباشته‌شده در اولین تسویه صورتحساب خواهد شد."
)
OBSERVER_NOT_MARKED = "ℹ️ <b>{admin}</b> در فهرست ناظران نیست."
OBSERVERS_LIST = "👁 فهرست ناظران (بدون فاکتور):\n\n{lines}"
OBSERVERS_NONE = "ℹ️ هیچ ناظری ثبت نشده است."
OBSERVER_LINE = "• {admin}"

BTN_BROADCAST = "📣 پیام همگانی"
ASK_BROADCAST_COLLECT = (
    "📣 <b>پیام همگانی</b>\n\n"
    "یک یا چند پیام از هر نوع (متن، عکس، ویدیو، آلبوم، ویس، فایل، استیکر یا پیام فوروارد شده) "
    "ارسال کنید. پیام‌ها در صف قرار می‌گیرند و دقیقاً به همان شکل برای کاربران فرستاده می‌شوند.\n\n"
    "در پایان روی «👁 پیش‌نمایش و ارسال» بزنید."
)
BTN_BROADCAST_PREVIEW = "👁 پیش‌نمایش و ارسال"
BTN_BROADCAST_CLEAR = "🗑 پاک کردن صف"
BTN_BROADCAST_CANCEL = "❌ لغو"
BROADCAST_QUEUED = "✅ به صف اضافه شد. تعداد پیام‌های صف: <b>{count}</b>"
BROADCAST_QUEUE_FULL = "⚠️ صف پر است. حداکثر {limit} پیام در هر ارسال مجاز است."
BROADCAST_QUEUE_EMPTY = "ℹ️ صف پیام خالی است. ابتدا یک یا چند پیام ارسال کنید."
BROADCAST_NO_COMMANDS = "ℹ️ دستورها (پیام‌هایی که با / شروع می‌شوند) به صف پیام همگانی اضافه نمی‌شوند."
BROADCAST_PREVIEW_FAILED = (
    "⚠️ پیش‌نمایش ارسال نشد. احتمالاً یکی از پیام‌های صف از نوعی است که تلگرام اجازه‌ی کپی آن را نمی‌دهد "
    "یا حذف شده است. صف را پاک کنید و دوباره بفرستید."
)
BROADCAST_CLEARED = "🗑 صف پیام پاک شد."
BROADCAST_CANCELLED = "🚫 ارسال پیام همگانی لغو شد."
BROADCAST_PREVIEW_HEADER = "👁 پیش‌نمایش پیام‌ها (به همین شکل ارسال می‌شود):"
BROADCAST_CHOOSE_AUDIENCE = (
    "📣 <b>{count}</b> پیام آماده ارسال است. مخاطبان را انتخاب کنید:"
)
BTN_BROADCAST_ALL = "📣 ارسال برای همه کاربران ربات ({count})"
BTN_BROADCAST_LINKED = "👥 فقط نماینده‌های دارای پنل ({count})"
BROADCAST_BUSY = "⏳ یک پیام همگانی در حال ارسال است. پس از پایان آن دوباره تلاش کنید."
BROADCAST_STARTED = "🚀 ارسال پیام همگانی برای <b>{total}</b> کاربر شروع شد. گزارش پایان کار فرستاده می‌شود."
BROADCAST_RESULT = (
    "📣 <b>ارسال پیام همگانی تمام شد.</b>\n"
    "✅ موفق: {sent}\n"
    "🚫 مسدود کرده‌اند: {blocked}\n"
    "❌ ناموفق: {failed}\n"
    "👥 مجموع: {total}\n"
    "⏱ مدت: {seconds} ثانیه"
)
BROADCAST_CRASHED = "❌ ارسال پیام همگانی با خطا متوقف شد. جزئیات در گزارش‌های سرور ثبت شده است."

BTN_TUTORIALS = "📚 آموزش‌ها"
NO_TUTORIALS = "ℹ️ هنوز آموزشی ثبت نشده است."
TUTORIALS_LIST_TEXT = "📚 لطفاً آموزش موردنظر را انتخاب نمایید:"
BTN_ADD_TUTORIAL = "➕ افزودن آموزش"
BTN_DELETE_TUTORIAL = "🗑 حذف آموزش"
BTN_VIEW_TUTORIALS = "👁 مشاهده آموزش‌ها"

# --- superadmin sections ---
BTN_SEC_PANELS = "🗄 مدیریت پنل‌ها"
BTN_SEC_FINANCE = "💳 امور مالی"
BTN_SEC_USERS = "👥 کاربران"
BTN_SEC_SETTINGS = "⚙️ تنظیمات"
BTN_BACK = "🔙 بازگشت"
SECTION_PANELS = "🗄 مدیریت پنل‌ها — یک گزینه را انتخاب نمایید:"
SECTION_FINANCE = "💳 امور مالی — یک گزینه را انتخاب نمایید:"
SECTION_USERS = "👥 کاربران — یک گزینه را انتخاب نمایید:"
SECTION_SETTINGS = "⚙️ تنظیمات — یک گزینه را انتخاب نمایید:"
SECTION_TUTORIALS = "📚 آموزش‌ها — یک گزینه را انتخاب نمایید:"
BACK_TO_MENU = "🔙 منوی اصلی"
TUTORIALS_DELETE_TEXT = "🗑 کدام آموزش حذف شود؟"
CONFIRM_DELETE_TUTORIAL = (
    "🗑 حذف آموزش «{title}»\n\n"
    "این عمل قابل بازگشت نیست؛ آیا مطمئن هستید؟"
)
BTN_CONFIRM_DELETE = "🗑 بله، حذف شود"
BTN_KEEP = "↩️ انصراف"
TUTORIAL_DELETED = "✅ آموزش «{title}» حذف شد."
TUTORIAL_NOT_FOUND = "⚠️ این آموزش پیش‌تر حذف شده است."
DELETE_CANCELLED = "↩️ حذف لغو شد."
ASK_TUTORIAL_TITLE = "📚 لطفاً عنوان آموزش را وارد نمایید:"
ASK_TUTORIAL_CONTENT = (
    "📎 محتوای آموزش را ارسال نمایید.\n\n"
    "▫️ می‌توانید پست موردنظر را از کانال آموزش‌ها فوروارد کنید (پیشنهادی — "
    "با ویرایش پست در کانال، آموزش هم به‌روز می‌شود)\n"
    "▫️ یا مستقیماً متن، عکس، ویدیو یا فایل بفرستید"
)
INVALID_TUTORIAL_CONTENT = "⚠️ نوع محتوای ارسالی پشتیبانی نمی‌شود. لطفاً متن، عکس، ویدیو یا فایل ارسال نمایید."
TUTORIAL_ADDED_CONFIRM = "✅ آموزش «{title}» با موفقیت اضافه شد."
TUTORIAL_UNAVAILABLE = (
    "⚠️ در حال حاضر این آموزش در دسترس نیست. لطفاً به پشتیبانی اطلاع دهید."
)

# --- one list of bills: invoices and weekly credit are the same thing to a customer ---
TIMING_OPEN = "♾ بدون مهلت"
TIMING_DUE_IN = "⏳ {days} روز تا موعد"
TIMING_DUE_TODAY = "⏳ موعد: امروز"
TIMING_OVERDUE = "⏰ {days} روز از موعد گذشته"
TIMING_OVERDUE_TODAY = "⏰ موعد امروز گذشت"
WHEN_TODAY = "امروز"
WHEN_DAYS_AGO = "{days} روز پیش"

BILLS_SUMMARY = (
    "🧾 <b>فاکتورهای باز</b>\n"
    "━━━━━━━━━━━━━━━\n"
    "💰 جمع کل مطالبات: <b>{total:,}</b> تومان\n"
    "👥 {customers} مشتری · 🧾 {count} مورد\n"
    "⏰ سررسید گذشته: {overdue_count} مورد — {overdue_total:,} تومان"
)
BILLS_CUSTOMER_HEADER = (
    "👤 <b>{name}</b> · {mention} · <code>{telegram_id}</code>\n"
    "💰 جمع بدهی: <b>{total:,}</b> تومان\n"
)
BILL_INVOICE_ITEM = (
    "\n🧾 فاکتور #{id} — <b>{amount:,}</b> تومان\n"
    "      📝 {description}\n"
    "      {timing}\n"
)
BILL_WEEKLY_ITEM = (
    "\n🗓 پرداخت هفتگی · {username} — <b>{amount:,}</b> تومان\n"
    "      {timing}\n"
)
BILL_LAST_WARNED = "      🔔 آخرین هشدار: {when}\n"
BTN_WARN_INVOICE = "⚠️ هشدار عدم پرداخت · فاکتور #{id}"
BTN_WARN_WEEKLY = "⚠️ هشدار عدم پرداخت · {username}"

MY_BILLS_SUMMARY = (
    "🧾 <b>بدهی‌های پرداخت‌نشده‌ی شما</b>\n"
    "💰 جمع بدهی: <b>{total:,}</b> تومان · {count} مورد"
)
MY_BILL_INVOICE = (
    "🧾 فاکتور #{id}\n\n"
    "💰 مبلغ قابل پرداخت: {amount:,} تومان\n"
    "📝 بابت: {description}\n"
    "{timing}\n\n"
    "برای پرداخت، دکمه‌ی زیر را بزنید."
)
MY_BILL_WEEKLY = (
    "🗓 پرداخت هفتگی\n\n"
    "▪️ پنل: {username}\n"
    "💰 مبلغ قابل پرداخت: {amount:,} تومان\n"
    "{timing}\n\n"
    "برای پرداخت، دکمه‌ی زیر را بزنید."
)

# Sent when the superadmin presses a warning button, but worded as a notice from
# the billing system itself, the same voice as the automatic reminders.
NONPAYMENT_WARNING = (
    "🔔 <b>اطلاعیه‌ی سیستم — عدم پرداخت</b>\n"
    "━━━━━━━━━━━━━━━\n"
    "{subject}\n"
    "💰 مبلغ بدهی: <b>{amount:,}</b> تومان\n"
    "{days_line}\n\n"
    "⛔️ در صورت عدم پرداخت، {service} شما به‌صورت خودکار معلق خواهد شد.\n"
    "برای جلوگیری از تعلیق، از دکمه‌ی زیر اقدام به پرداخت نمایید."
)
WARN_SUBJECT_INVOICE = "🧾 فاکتور #{id} — {description}"
WARN_SUBJECT_WEEKLY = "🗓 پرداخت هفتگی پنل «{username}»"
WARN_DAYS_OVERDUE = "⏰ {days} روز از موعد پرداخت بدهی شما گذشته است."
WARN_DAYS_SINCE_ISSUED = "⏰ {days} روز از ثبت بدهی شما گذشته است."
WARN_UNPAID = "⏰ بدهی شما هنوز تسویه نشده است."
WARN_SERVICE_PANEL = "پنل"
WARN_SERVICE_GENERIC = "سرویس"

# --- acting on a customer, not on each separate debt ---
BTN_WARN_CUSTOMER = "⚠️ یادآوری پرداخت"
BTN_PAY_BILL_INVOICE = "💳 پرداخت فاکتور #{id}"
BTN_PAY_BILL_WEEKLY = "💳 پرداخت پنل {username}"
WARN_ITEM_INVOICE = "▫️ فاکتور #{id} — {amount:,} تومان\n     {timing}\n"
WARN_ITEM_WEEKLY = "▫️ پرداخت هفتگی · {username} — {amount:,} تومان\n     {timing}\n"
NONPAYMENT_WARNING_MULTI = (
    "🔔 <b>اطلاعیه‌ی سیستم — عدم پرداخت</b>\n"
    "━━━━━━━━━━━━━━━\n"
    "{items}"
    "━━━━━━━━━━━━━━━\n"
    "💰 جمع بدهی: <b>{total:,}</b> تومان\n\n"
    "⛔️ در صورت عدم پرداخت، {service} شما به‌صورت خودکار معلق خواهد شد.\n"
    "برای جلوگیری از تعلیق، از دکمه‌های زیر اقدام به پرداخت نمایید."
)
WARNING_SENT_TOAST = "⚠️ هشدار ارسال شد."
WARNING_NOT_DELIVERED = "⚠️ ارسال هشدار ناموفق بود (احتمالاً کاربر ربات را مسدود کرده است)."
WARNING_BILL_GONE = "ℹ️ این بدهی دیگر باز نیست (احتمالاً تسویه شده است)."

# --- the week's sales ---
BTN_SALES_REPORT = "📈 فروش ۷ روز اخیر"
SALES_HEADER = "📈 <b>فروش ۷ روز گذشته</b>\n━━━━━━━━━━━━━━━\n"
SALES_DAY_LINE = (
    "▫️ <b>{day}</b>\n"
    "     💰 {amount:,} تومان · 📊 {gb:g} گیگ · {count} فروش\n"
)
SALES_DAY_EMPTY = "▫️ {day}\n     — بدون فروش\n"
SALES_FOOTER = (
    "━━━━━━━━━━━━━━━\n"
    "💰 جمع هفته: <b>{total:,}</b> تومان\n"
    "📊 مجموع حجم: {gb:g} گیگابایت · {count} فروش\n"
    "🧮 میانگین روزانه: {average:,} تومان\n"
    "🧾 {methods}"
)
SALES_METHOD_LABELS = {
    "card": "کارت",
    "wallet": "کیف پول",
    "shop": "خرید پنل جدید",
    "weekly": "هفتگی",
    "invoice": "فاکتور",
    "grant": "افزودن دستی",
    "settlement": "تسویه‌ی هفتگی",
    "wallet_charge": "شارژ کیف پول",
    "bf_card": "بلک‌فرایدی کارت",
    "bf_wallet": "بلک‌فرایدی کیف پول",
    "bf_discount": "تخفیف بلک‌فرایدی",
}
SALES_EMPTY = "📈 در ۷ روز گذشته فروشی ثبت نشده است."
SALES_NONE_THIS_WEEK = "▫️ در این ۷ روز فروشی ثبت نشده است.\n"
# Payments made against weekly credit: money in, but not new sales.
SALES_SETTLED_HEADER = "\n💵 <b>تسویه‌های هفتگی دریافت‌شده</b>\n"
SALES_SETTLED_LINE = "▫️ {day} · <b>{username}</b> · {amount:,} تومان\n"
SALES_SETTLED_MORE = "     … و {count} پرداخت دیگر\n"
SALES_SETTLED_TOTAL = "━━━━━━━━━━━━━━━\n💰 جمع تسویه‌ها: <b>{total:,}</b> تومان · {count} پرداخت\n"

# --- one panel's traffic history ---
BTN_PANEL_HISTORY = "📜 تاریخچه‌ی شارژ"
BTN_HISTORY = "📜 تاریخچه"
ASK_HISTORY_USERNAME = "📜 نام کاربری پنل را وارد نمایید:"
HISTORY_HEADER = "📜 <b>تاریخچه‌ی شارژ پنل «{username}»</b>\n━━━━━━━━━━━━━━━\n"
HISTORY_LINE = "▫️ <b>{day}</b>\n     ‎+{gb:g} گیگ · {method} · {amount:,} تومان\n"
HISTORY_LINE_FREE = "▫️ <b>{day}</b>\n     ‎+{gb:g} گیگ · {method}\n"
HISTORY_FOOTER = "━━━━━━━━━━━━━━━\n📊 مجموع: {gb:g} گیگابایت در {count} نوبت"
HISTORY_EMPTY = "📜 برای پنل «{username}» تا کنون شارژی ثبت نشده است."

# --- the nightly summary ---
BTN_DIGEST = "📋 خلاصه‌ی امروز"
DIGEST_HEADER = "📋 <b>خلاصه‌ی امروز</b> · {day}\n━━━━━━━━━━━━━━━\n"
DIGEST_SALES = "💰 فروش امروز: <b>{amount:,}</b> تومان · {gb:g} گیگ · {count} فروش\n"
DIGEST_NO_SALES = "💰 فروش امروز: بدون فروش\n"
DIGEST_SETTLED = "💵 تسویه‌ی هفتگی امروز: <b>{amount:,}</b> تومان · {count} پرداخت\n{payers}"
DIGEST_SETTLED_LINE = "     ▫️ {username} — {amount:,} تومان\n"
DIGEST_SETTLED_MORE = "     … و {count} پرداخت دیگر\n"
DIGEST_WALLET_CHARGED = (
    "💼 شارژ کیف پول امروز: <b>{amount:,}</b> تومان · {count} پرداخت\n{payers}"
)
DIGEST_WALLET_CHARGE_LINE = "     ▫️ {who} — {amount:,} تومان\n"
DIGEST_PENDING = "🧾 رسیدهای در انتظار: {count} مورد ({amount:,} تومان)\n"
DIGEST_NO_PENDING = "🧾 رسید در انتظاری نیست ✅\n"
DIGEST_OVERDUE = "⏰ بدهی سررسیدگذشته: {count} مورد ({amount:,} تومان)\n"
DIGEST_NO_OVERDUE = "⏰ بدهی سررسیدگذشته‌ای نیست ✅\n"
DIGEST_LOW_PANELS = "\n📉 <b>پنل‌های رو به اتمام</b> (زیر {threshold:g} گیگ):\n{panels}"
DIGEST_LOW_PANEL_LINE = "     ▫️ {username} — {remaining_gb:.1f} گیگ\n"
DIGEST_MORE_PANELS = "     … و {count} پنل دیگر\n"
DIGEST_NO_LOW_PANELS = "\n📉 پنلی در آستانه‌ی اتمام نیست ✅"
DIGEST_PANELS_UNAVAILABLE = "\n📉 وضعیت پنل‌ها در دسترس نبود."

# --- who may see the wallet, and so the card number ---
WALLET_NOT_AVAILABLE = "ℹ️ کیف پول پس از فعال‌شدن حساب شما در دسترس خواهد بود."
ACCOUNT_ACTIVATED = "💼 کیف پول و بخش فاکتورها برای حساب شما فعال شد."

# --- automatic approval ---
BTN_TOGGLE_AUTO_APPROVE = "🤖 تأیید خودکار رسیدها"
AUTO_APPROVE_ON = (
    "🤖 تأیید خودکار روشن شد.\n\n"
    "از این لحظه هر رسیدی که برسد، یک دقیقه بعد بدون بررسی تأیید می‌شود. "
    "رسید همچنان برای شما ارسال می‌شود و اگر در همان یک دقیقه «رد» را بزنید، تأیید نمی‌شود.\n\n"
    "رسیدهایی که از قبل در انتظار بوده‌اند دست نمی‌خورند."
)
AUTO_APPROVE_OFF = "✋ تأیید خودکار خاموش شد. رسیدها دوباره منتظر بررسی شما می‌مانند."
AUTO_APPROVE_CAPTION_NOTE = "\n\n🤖 تأیید خودکار روشن است — این رسید یک دقیقه پس از دریافت تأیید می‌شود."
AUTO_APPROVED_NOTICE = (
    "🤖 تأیید خودکار\n\n"
    "🧾 رسید #{id} — {kind}\n"
    "👤 آیدی عددی: <code>{telegram_id}</code>\n"
    "💰 مبلغ: {amount:,} تومان"
)
AUTO_APPROVE_FAILED_NOTICE = (
    "⚠️ تأیید خودکار رسید #{id} انجام نشد و برای بررسی دستی باقی ماند.\n"
    "علت: {reason}"
)


# --- shop mode ---
SHOP_WELCOME = "🛒 فروشگاه MIT Panel\n\nیکی از پلن‌های زیر را انتخاب کنید:"
SHOP_ASK_TRAFFIC = "📦 چند گیگابایت ترافیک نیاز دارید؟"
SHOP_CUSTOM_AMOUNT = "💡 مقدار دلخواه را وارد کنید (GB):"
SHOP_ASK_PANEL = "🖥 پنل مورد نظر را انتخاب کنید:"
SHOP_ASK_USERNAME = "👤 نام کاربری دلخواه خود را وارد کنید:\n(فقط حروف انگلیسی، عدد و <code>_ . -</code>، بین ۳ تا ۵۰ کاراکتر، شروع با حرف یا عدد)"
SHOP_ASK_PASSWORD = "🔑 رمز عبور دلخواه خود را وارد کنید:\n(۸ تا ۱۰۰ کاراکتر، ترکیب حروف انگلیسی و عدد، بدون فاصله)"
SHOP_USERNAME_TAKEN = "⚠️ این نام کاربری قبلاً استفاده شده. نام دیگری وارد کنید."
SHOP_PASSWORD_WEAK = "⚠️ رمز عبور باید ۸ تا ۱۰۰ کاراکتر، فقط از حروف انگلیسی، عدد و نمادها، بدون فاصله و شامل حداقل یک حرف و یک عدد باشد."
SHOP_PANEL_INFO = "🖥 پنل: {panel}\n📦 ترافیک: {gb} GB\n💰 قیمت: {price:,} تومان"
SHOP_CARD_INSTRUCTIONS = (
    "💳 کارت بانکی:\n<code>{card}</code>\n\n"
    "مبلغ {price:,} تومان را به این کارت واریز کنید\n"
    "و سپس رسید پرداخت را ارسال نمایید."
)
SHOP_RECEIPT_PROMPT = "🧾 رسید پرداخت را ارسال کنید:"
SHOP_REQUEST_SUBMITTED = "✅ درخواست شما ثبت شد و در انتظار بررسی مدیریت است."
SHOP_RECEIPT_WARNING = "\n\n⚠️ لطفاً رسید پرداخت را مجدداً ارسال نکنید. درخواست شما ثبت شده و در حال بررسی است."
RECEIPT_WARNING = "\n\n⚠️ لطفاً رسید پرداخت را مجدداً ارسال نکنید. درخواست شما ثبت شده و در حال بررسی است."
STRAY_PHOTO_GUIDANCE = (
    "🖼 تصویر دریافت شد، اما هیچ درخواست فعالی برای ثبت آن وجود ندارد.\n\n"
    "اگر این رسید پرداخت است: ابتدا از منوی اصلی گزینهٔ مربوطه را انتخاب کنید "
    "(🛒 درخواست پنل یا ⬆️ شارژ حجم یا 💼 کیف پول) و پس از نمایش شماره کارت، "
    "رسید را در همان مرحله ارسال نمایید."
)
STRAY_PHOTO_MISPLACED = (
    "⚠️ در این مرحله فقط متن قابل قبول است.\n\n"
    "اگر این تصویر رسید پرداخت است، لطفاً تا نمایش شماره کارت ادامه دهید؛ "
    "رسید را در همان مرحله ارسال نمایید."
)
SHOP_REQUEST_APPROVED = (
    "🎉 پنل شماره {panel_number} شما آماده است!\n\n"
    "👤 نام کاربری: <code>{username}</code>\n"
    "🔑 رمز عبور: <code>{password}</code>\n\n"
    "برای مدیریت پنل خود از منوی زیر استفاده کنید."
)
SHOP_REQUEST_REJECTED = "❌ درخواست شما رد شد.\nعلت: {reason}"
SHOP_ALREADY_PENDING = "⚠️ شما یک درخواست در حال بررسی دارید. لطفاً منتظر بمانید."
SHOP_ALREADY_HAS_PANEL = (
    "⚠️ شما از قبل پنل دارید. می‌توانید برای پنل اضافه هم درخواست ثبت کنید.\n\n"
    "💡 اگر برای دیگران نیاز به پنل دارید، می‌توانید درخواست کد رفرال بدهید. "
    "با کد رفرال، آن‌ها می‌توانند با تخفیف ویژه از ربات خرید کنند "
    "و درصدی از خرید آن‌ها نیز به شما تعلق می‌گیرد.\n\n"
    "📝 برای درخواست کد رفرال، از منوی زیر استفاده کنید."
)
SHOP_PANELS_HEADER = "🖥 پنل‌های موجود:"
CHOOSE_PANEL_FOR_INVOICE = "پنلی را که این فاکتور مربوط به آن است انتخاب کنید:"
CHOOSE_PANEL_NOTE = "برای افزودن یا ویرایش یادداشت، پنل را انتخاب کنید:"

# --- referral ---
REFERRAL_ASK_CODE = "🔑 کد رفرال را وارد کنید (یا رد شید):"
REFERRAL_INVALID = "❌ کد رفرال نامعتبر یا غیرفعال است."
REFERRAL_APPLIED = "✅ کد رفرال اعمال شد! قیمت ویژه: {price:,} تومان/GB"
REFERRAL_BONUS_NOTIFY = "🎉 {gb} GB ترافیک رایگان از رفرال {user} به پنل شما اضافه شد!"
REFERRAL_CODE_SET = "✅ کد رفرال «{code}» برای شما ایجاد شد.\nاین کد را با کاربران خود به اشتراک بگذارید."
REFERRAL_CODE_EXISTS = "⚠️ شما از قبل کد رفرال دارید: {code}"
REFERRAL_NO_CODE = "ℹ️ شما هنوز کد رفرال ندارید."
REFERRAL_CODES_HEADER = "🔑 کدهای رفرال:\n\n"
REFERRAL_CODE_LINE = "• کد: {code} | مالک: {owner} | بونوس: {bonus}% | قیمت: {price:,} | وضعیت: {status}"
REFERRAL_CODES_NONE = "ℹ️ هیچ کد رفرالی ثبت نشده."
REFERRAL_ASK_OWNER = "👤 آیدی عددی مالک رفرال را وارد کنید:"
REFERRAL_ASK_CODE_STR = "🔑 کد رفرال را وارد کنید:"
REFERRAL_ASK_BONUS = "📊 درصد بونوس رفرال را وارد کنید (مثلاً 12):"
REFERRAL_ASK_PRICE = "💰 قیمت هر GB برای کاربران رفرالی را وارد کنید (تومان):"
REFERRAL_CREATED = "✅ کد رفرال ایجاد شد."

# --- panel link ---
PANEL_LINK_INFO = (
    "👤 نام کاربری: <code>{username}</code>\n"
    "🔑 رمز عبور: <code>{password}</code>"
)

# --- panel request approval (superadmin) ---
PANEL_REQUEST_HEADER = "🛒 درخواست پنل جدید از @{username} (ID: <code>{telegram_id}</code>)"
PANEL_REQUEST_INFO = "🖥 پنل: {panel}\n📦 ترافیک: {gb} GB\n💰 مبلغ: {price:,} تومان"
PANEL_NUMBER_LABEL = "شماره پنل: {panel_number}"
PANEL_REQUEST_APPROVED = "✅ درخواست پنل تأیید و ایجاد شد."
PANEL_REQUEST_REJECTED = "❌ درخواست پنل رد شد."

# --- button labels ---
BTN_SKIP = "⏭ رد شدن"
BTN_MY_REFERRAL = "🔑 کد رفرال من"
BTN_REQUEST_PANEL = "🛒 درخواست پنل"
BTN_MANAGE_REFERRALS = "🔑 مدیریت رفرال‌ها"
BTN_ADD_REFERRAL_CODE = "➕ افزودن کد رفرال"
BTN_LIST_REFERRAL_CODES = "📋 لیست کدهای رفرال"
BTN_DISABLE_REFERRAL = "🚫 غیرفعال کردن کد"
BTN_APPROVE_REQUEST = "✅ تأیید"
BTN_REJECT_REQUEST = "❌ رد"

# --- delete panel ---
BTN_DELETE_ADMIN = "🗑 حذف پنل"
DELETE_ADMIN_ASK = "👤 نام کاربری پنلی که می‌خواهید حذف کنید را وارد نمایید:"
DELETE_ADMIN_CONFIRM = "⚠️ آیا از حذف پنل «{username}» مطمئن هستید؟"
DELETE_ADMIN_YES = "✅ بله، حذف شود"
DELETE_ADMIN_NO = "❌ خیر، انصراف"
DELETE_ADMIN_SUCCESS_SUPERADMIN = (
    "✅ پنل «{username}» از MIT Panel حذف شد.\n\n"
    "⚠️ لطفاً پنل مربوطه را به صورت دستی از مرزبان نیز حذف نمایید."
)
DELETE_ADMIN_SUCCESS_OWNER = "⚠️ پنل شما با نام کاربری «{username}» حذف شد."
DELETE_ADMIN_FAILED = "⚠️ حذف پنل ناموفق بود: {error}"

# --- support ---
BTN_SUPPORT = "📞 پشتیبانی"
SUPPORT_TEXT = (
    "📞 پشتیبانی MIT Panel\n\n"
    "برای ارتباط با پشتیبانی، به اکانت زیر پیام دهید:\n\n"
    "👉 @MITsupports\n\n"
    "🆔 آیدی عددی شما: <code>{user_id}</code>\n"
    "این آیدی را به پشتیبانی بدهید تا سریع‌تر به شما رسیدگی شود."
)

# --- panel preview (what does the panel look like) ---
BTN_PANEL_PREVIEW = "🎨 ظاهر پنل چطوریه؟"
PANEL_PREVIEW_CAPTION = (
    "🌶 توی یک دقیقه پنلتو شارژ کن!\n\n"
    "🎈 Channel: @MITVPN\n"
    "🥤 Support: @MITsupports"
)

# --- referral code request ---
BTN_REQUEST_REFERRAL = "📝 درخواست کد رفرال"
REFERRAL_REQUEST_SUBMITTED = (
    "✅ درخواست شما ثبت شد و منتظر تأیید ادمین است.\n"
    "پس از تأیید، کد رفرال شما ایجاد خواهد شد."
)
REFERRAL_REQUEST_ALREADY_PENDING = "⚠️ شما از قبل یک درخواست رفرال در حال بررسی دارید."
REFERRAL_REQUEST_APPROVED_NOTIFY = (
    "🎉 درخواست کد رفرال شما تأیید شد!\n\n"
    "کد رفرال شما: <code>{code}</code>\n"
    "بونوس: {bonus}%\n"
    "قیمت ادمین‌های شما به ازای هر گیگ: {price:,} تومان\n\n"
    "این کد را با زیرمجموعه‌های خود به اشتراک بگذارید."
)
REFERRAL_REQUEST_REJECTED_NOTIFY = "❌ درخواست کد رفرال شما رد شد.\nعلت: {reason}"

# --- referral request for users without panels ---
REFERRAL_BENEFITS_NO_PANEL = (
    "📝 درخواست کد رفرال\n\n"
    "شما هنوز پنل ندارید.\n\n"
    "✨ مزایای داشتن رفرال:\n"
    "• می‌تونی همکارات رو زیر مجموعه خودت کنی\n"
    "• درصدی از خرید اونها رو خودت رایگان هدیه بگیری\n\n"
    "💡 برای مصارف بالا و با هماهنگی مدیریت فعال می‌شود.\n\n"
    "⚠️ برای درخواست کد رفرال، ابتدا باید پنل خریداری کنید."
)

# --- superadmin referral request management ---
BTN_APPROVE_REFERRAL = "✅ تأیید درخواست"
BTN_REJECT_REFERRAL = "❌ رد درخواست"
SUPERADMIN_REFERRAL_REQUEST = (
    "📝 درخواست کد رفرال جدید\n\n"
    "👤 کاربر: @{username} (ID: <code>{user_id}</code>)\n"
    "{panel_info}"
    "📅 تاریخ: {date}"
)
ASK_REJECT_REFERRAL_REASON = "💬 دلیل رد درخواست را وارد کنید (یا انصراف بزنید):"

BTN_PENDING_REFERRAL_REQUESTS = "📋 درخواست‌های رفرال در انتظار"
NO_PENDING_REFERRAL_REQUESTS = "ℹ️ در حال حاضر درخواست رفرال در انتظاری وجود ندارد."
PENDING_REFERRAL_REQUEST_LINE = (
    "📝 درخواست #{id}\n"
    "👤 کاربر: @{username} (ID: <code>{telegram_id}</code>)\n"
    "{panel_info}"
    "📅 تاریخ: {date}"
)

# ── Usage sync: users created outside the bot ──
# Wording fixed on purpose: this is read out as a debt notice.
USAGE_SYNC_INVOICE = (
    "ربات تلگرامی فروش شما در حال ساخت کانفیگ هایی خارج از اعتبار پنل شما هست "
    "{extra_gb} گیگ اضافه ساخته شده و بدهی شما {debt_gb} هست لطفا سریعتر نسبت به "
    "تسویه این بدهی و شارژ مجدد پنل اقدام کنید درصورت عدم تسویه ربات فروش متوقف خواهد شد"
)
USAGE_SYNC_REPORT = "گزارش همگام‌سازی کاربران پنل‌ها\n\n{body}"
USAGE_SYNC_PAID_CUSTOMER = "بدهی با موفقیت پرداخت شد اکنون باید پنل خود را برای ادامه فرایند شارژ کنید"

BTN_PANEL_LOGIN_VPN = "ورود به پنل با VPN"
BTN_PANEL_LOGIN_DIRECT = "ورود به پنل بدون VPN"
# A reseller's login link when the settings give no VPN / direct distinction.
BTN_RB_LOGIN = "🔗 ورود به پنل"
PANEL_MENU_PROMPT = "برای ادامه از منوی زیر استفاده کنید."

# Optional monthly bot hosting, separate from traffic purchases.
BTN_BOT_MAINTENANCE = "🛠 فاکتور نگهداری ربات"
MAINT_BAD_PRICE = "قیمت یورویی باید بین ۰٫۰۱ و ۱۰۰۰۰ و حداکثر دو رقم اعشار باشد."
MAINT_BOT_NOT_FOUND = "ربات پیدا نشد."
MAINT_INELIGIBLE = "ربات و ادمین آن باید فعال باشند و شناسه تلگرام معتبر داشته باشند. برای ادمین ناظر فاکتور صادر نمی‌شود."
MAINT_DESCRIPTION = "نگهداری ربات {bot}\nدوره: {start} تا {end}"
MAINT_INVOICE = (
    "🧾 <b>فاکتور نگهداری ربات #{id}</b>\n\n{description}\n\n"
    "مبلغ قابل پرداخت: <b>{amount:,} تومان</b>\n"
    "مهلت پرداخت: سه روز پس از ارسال این پیام."
)

MAINT_RATE_UNAVAILABLE = "⚠️ دریافت نرخ معتبر یورو برای فاکتور نگهداری ممکن نشد. صدور فاکتور به تعویق افتاد و خودکار دوباره تلاش می‌شود؛ مبلغ تخمینی صادر نشده است."
MAINT_SKIPPED = "⚠️ نگهداری ربات {bot}: تعداد {count} دوره گذشته بدون صدور فاکتور رد شد؛ فقط دوره جاری محاسبه شد."
MAINT_DELIVERY_FAILED = "⚠️ ارسال فاکتور نگهداری #{id} ناموفق بود. همان فاکتور دوباره ارسال می‌شود؛ تا ارسال موفق، سررسید و قفل خودکار ندارد."
MAINT_OVERVIEW = (
    "🛠 <b>نگهداری ماهانه ربات‌ها</b>\nقیمت هر ربات: <b>{price} یورو</b>\n"
    "منبع نرخ: PriceDB / TGJU (بازار آزاد)، بدون کلید API.\n"
    "فعال‌سازی، فاکتور دوره اول را در اجرای بعدی (حداکثر یک دقیقه) صادر می‌کند. "
    "غیرفعال‌سازی فقط صدور دوره‌های بعد را متوقف می‌کند.\n\n"
    "ربات مورد نظر را انتخاب کنید:"
)
MAINT_BOT_DETAILS = (
    "ربات: <b>{bot}</b>\nادمین: {admin}\nصدور خودکار: {enabled}\n"
    "واجد شرایط: {eligible}\nتاریخ اجرای بعدی: {next_due}\n"
    "آخرین فاکتور: {invoice}\n"
)
MAINT_ON = "فعال"
MAINT_OFF = "غیرفعال"
MAINT_YES = "بله"
MAINT_NO = "خیر"
MAINT_ENABLE = "فعال‌کردن صدور فاکتور"
MAINT_DISABLE = "غیرفعال‌کردن صدور فاکتور"
MAINT_SET_PRICE = "تغییر قیمت یورویی"
MAINT_BACK = "بازگشت به فهرست"
MAINT_ASK_PRICE = "قیمت ماهانه هر ربات را به یورو بفرستید (مثلاً 1 یا 1.50). قیمت جدید فقط روی فاکتورهای بعدی اعمال می‌شود."
MAINT_PRICE_SAVED = "✅ قیمت نگهداری ماهانه روی {price} یورو تنظیم شد."
MAINT_SAVED = "✅ تنظیم صدور فاکتور ذخیره شد."
MAINT_NO_INVOICE = "هنوز صادر نشده"
MAINT_NO_DATE = "—"
MAINT_NO_BOTS = "هنوز رباتی ثبت نشده است."
MAINT_NEXT = "صفحه بعد"
MAINT_PREVIOUS = "صفحه قبل"


# --- Black Friday ---
BTN_BLACK_FRIDAY = "بلک‌فرایدی 🎁"
BF_START_PROMO = (
    "🎁 <b>جشنواره‌ی بلک‌فرایدی MIT Panel در جریان است!</b>\n"
    "━━━━━━━━━━━━━━━\n"
    "⏳ زمان باقی‌مانده تا پایان جشنواره: <b>{left}</b>\n\n"
    "{offer}\n\n"
    "برای دیدن بسته‌ها، دکمه‌ی زیر یا «بلک‌فرایدی 🎁» در منو را بزنید."
)
BF_START_OFFER_GIFT = (
    "اگر همین حالا پنل تهیه کنید، هم از <b>تخفیف ویژه</b> بهره‌مند می‌شوید "
    "و هم <b>حجم هدیه</b> دریافت می‌کنید. 🎉"
)
BF_START_OFFER_PLAIN = "اگر همین حالا پنل تهیه کنید، از <b>تخفیف ویژه</b> بهره‌مند می‌شوید. 🎉"
BF_TIME_LEFT_DAYS_HOURS = "{days} روز و {hours} ساعت"
BF_TIME_LEFT_DAYS = "{days} روز"
BF_TIME_LEFT_HOURS = "{hours} ساعت"
BF_TIME_LEFT_UNDER_HOUR = "کمتر از یک ساعت"
BTN_BF_STATS = "📊 آمار بلک‌فرایدی"
BTN_BF_OPEN = "🎁 ورود به بخش بلک‌فرایدی"
BTN_BF_CUSTOM = "✏️ حجم دلخواه"
BF_PACKAGE_LABEL = "{paid:,} گیگ + {gift:,} گیگ هدیه"
BF_PACKAGE_LABEL_NO_GIFT = "{paid:,} گیگ"
BF_BTN_PAY_DEBT = "💳 تسویه‌ی بدهی پنل {username} — {amount:,} تومان"
BF_BTN_PAY_INVOICE = "💳 پرداخت فاکتور #{id} — {amount:,} تومان"

BF_ENDED = (
    "⏳ دوره‌ی بلک‌فرایدی به پایان رسیده است.\n"
    "برای خرید حجم می‌توانید از منوی اصلی گزینه‌ی شارژ حجم را انتخاب نمایید."
)
BF_ENDED_PAYMENT = (
    "⏳ دوره‌ی بلک‌فرایدی به پایان رسیده است و این پرداخت انجام نشد. "
    "موجودی کیف پول شما تغییری نکرد."
)
BF_NOT_AVAILABLE = "⚠️ این بخش در دسترس نیست. لطفاً از منوی اصلی دوباره تلاش نمایید."
BF_MENU_INTRO = (
    "🎁 <b>بلک‌فرایدی</b>\n"
    "━━━━━━━━━━━━━━━\n"
    "▪️ پنل: <b>{username}</b>\n"
    "💰 قیمت هر گیگابایت برای شما: <b>{price:,g}</b> تومان\n"
    "{gift_note}\n"
    "حجم موردنظر خود را انتخاب نمایید:"
)
BF_GIFT_NOTE = "🎁 با خرید هر بسته، حجم هدیه هم به پنل شما اضافه می‌شود.\n"
BF_NO_GIFT_NOTE = (
    "ℹ️ قیمت اختصاصی شما از قیمت بلک‌فرایدی کمتر یا برابر است. "
    "خرید با همان قیمت انجام می‌شود و حجم هدیه شامل آن نیست.\n"
)
BF_ASK_CUSTOM = (
    "✏️ حجم موردنظر را به گیگابایت وارد کنید (از {min_gb:,} تا {max_gb:,} گیگابایت).\n"
    "برای حجم دلخواه، حجم هدیه در نظر گرفته نمی‌شود."
)
BF_CUSTOM_INVALID = "⚠️ عدد وارد شده معتبر نیست."
BF_CUSTOM_OUT_OF_RANGE = "⚠️ حجم باید بین {min_gb:,} و {max_gb:,} گیگابایت باشد."
BF_QUOTE = (
    "🎁 <b>فاکتور بلک‌فرایدی</b>\n\n"
    "▪️ پنل: {username}\n"
    "📊 حجم خریداری‌شده: {paid_gb:g} گیگابایت\n"
    "{gift_line}"
    "📦 مجموع حجم اضافه‌شده به پنل: {granted_gb:g} گیگابایت\n"
    "💰 مبلغ قابل پرداخت: <b>{total:,}</b> تومان\n"
    "{saving_line}\n"
    "روش پرداخت را انتخاب نمایید:"
)
BF_GIFT_LINE = "🎁 حجم هدیه: {gift_gb:g} گیگابایت\n"
BF_SAVING_LINE = "✅ صرفه‌جویی نسبت به قیمت عادی شما: {saving:,} تومان\n"
BF_PAYMENT_ONLY_NOTE = "💳 پرداخت در این بخش فقط کارت به کارت یا کیف پول است."

BF_BLOCKED_BY_DEBT = (
    "⚠️ برای خرید در طرح بلک‌فرایدی، ابتدا باید بدهی‌ها و فاکتورهای باز خود را تسویه کنید.\n\n"
    "در همین دوره می‌توانید آن‌ها را با نرخ بلک‌فرایدی تسویه نمایید. "
    "پس از تسویه، دوباره به این بخش بازگردید.\n\n"
    "{items}"
)
BF_ITEM_DEBT = (
    "▪️ بدهی هفتگی پنل <b>{username}</b>\n"
    "     مبلغ اصلی: {original:,} تومان\n"
    "     مبلغ بلک‌فرایدی: <b>{discounted:,}</b> تومان\n"
    "     {saving_part}\n"
)
BF_ITEM_INVOICE = (
    "▪️ فاکتور #{id}{panel_part}\n"
    "     مبلغ اصلی: {original:,} تومان\n"
    "     مبلغ بلک‌فرایدی: <b>{discounted:,}</b> تومان\n"
    "     {saving_part}\n"
)
BF_ITEM_PANEL_PART = " (پنل {panel})"
BF_ITEM_SAVING_PART = "صرفه‌جویی: {saving:,} تومان"
BF_ITEM_NO_SAVING_PART = "بدون تخفیف"
BF_PAY_ITEM = (
    "🎁 <b>تسویه با نرخ بلک‌فرایدی</b>\n\n"
    "{subject}\n"
    "💰 مبلغ اصلی: {original:,} تومان\n"
    "💰 مبلغ قابل پرداخت: <b>{discounted:,}</b> تومان\n"
    "{saving_line}\n"
    "روش پرداخت را انتخاب نمایید:"
)
BF_SUBJECT_DEBT = "▪️ بدهی هفتگی پنل: {username}"
BF_SUBJECT_INVOICE = "▪️ فاکتور #{id}"
BF_REQUOTED = "ℹ️ مبلغ نسبت به قبل تغییر کرده است. لطفاً مبلغ جدید را بررسی و دوباره روش پرداخت را انتخاب نمایید."
BF_ITEM_GONE = "ℹ️ این مورد دیگر باز نیست."
BF_NO_OPEN_ITEMS = "✅ بدهی یا فاکتور بازی برای شما ثبت نشده است."

BF_CARD_INSTRUCTIONS = (
    "💳 لطفاً مبلغ {price:,} تومان را به شماره کارت زیر واریز نمایید:\n\n"
    "<code>{card_number}</code>"
)
BF_RECEIPT_BLOCKED = (
    "⚠️ رسید ثبت نشد، چون اکنون بدهی یا فاکتور بازی برای شما وجود دارد و خرید بلک‌فرایدی "
    "فقط بدون بدهی ممکن است.\n"
    "اگر مبلغی واریز کرده‌اید، لطفاً با پشتیبانی تماس بگیرید."
)
BF_ITEM_RECEIPT_GONE = (
    "⚠️ رسید ثبت نشد، چون این مورد دیگر باز نیست.\n"
    "اگر مبلغی واریز کرده‌اید، لطفاً با پشتیبانی تماس بگیرید."
)
BF_WALLET_PAID_SUCCESS = (
    "✅ {paid_gb:g} گیگابایت خریداری شد{gift_part} و در مجموع {added_gb:g} گیگابایت "
    "به پنل «{username}» اضافه شد.\n"
    "📊 موجودی جدید پنل: {new_gb:.2f} گیگابایت\n"
    "💼 موجودی کیف پول: {balance:,} تومان"
)
BF_GIFT_PART = " و {gift_gb:g} گیگابایت هدیه گرفتید"
BF_WALLET_NOTIFY_SUPERADMIN = (
    "🎁 خرید بلک‌فرایدی از کیف پول\n\n"
    "▪️ پنل: {username}\n"
    "👤 آیدی عددی: {telegram_id}\n"
    "📊 حجم پرداختی: {paid_gb:g} گیگابایت\n"
    "🎁 حجم هدیه: {gift_gb:g} گیگابایت\n"
    "💰 مبلغ: {total:,} تومان"
)
BF_TOPUP_CAPTION = (
    "🎁 بلک‌فرایدی: درخواست شارژ حجم #{id}\n"
    "▪️ پنل: {username}\n"
    "👤 آیدی عددی: {telegram_id}\n"
    "📊 حجم پرداختی: {paid_gb:g} گیگابایت\n"
    "🎁 حجم هدیه: {gift_gb:g} گیگابایت\n"
    "📦 مجموع حجم: {granted_gb:g} گیگابایت\n"
    "💰 مبلغ: {total:,} تومان"
)
BF_SETTLEMENT_CAPTION = (
    "🎁 بلک‌فرایدی: تسویه‌ی بدهی هفتگی #{id}\n"
    "▪️ پنل: {username}\n"
    "👤 آیدی عددی: {telegram_id}\n"
    "💰 مبلغ پرداختی: {paid:,} تومان\n"
    "🧾 بدهی تسویه‌شونده: {credit:,} تومان"
)
BF_INVOICE_CAPTION = (
    "🎁 بلک‌فرایدی: پرداخت فاکتور #{invoice_id} (درخواست #{id})\n"
    "👤 آیدی عددی: {telegram_id}\n"
    "💰 مبلغ پرداختی: {paid:,} تومان\n"
    "🧾 مبلغ اصلی فاکتور: {credit:,} تومان"
)
BF_TOPUP_APPROVED_ADMIN = (
    "✅ خرید بلک‌فرایدی شما تأیید شد.\n"
    "{paid_gb:g} گیگابایت خریداری شد{gift_part} و در مجموع {added_gb:g} گیگابایت به پنل شما اضافه شد.\n"
    "موجودی جدید: {new_balance_gb:.2f} گیگابایت"
)
BF_SETTLEMENT_APPROVED_ADMIN = (
    "✅ تسویه‌ی شما با نرخ بلک‌فرایدی تأیید شد.\n"
    "💰 مبلغ پرداختی: {paid:,} تومان\n"
    "🧾 بدهی تسویه‌شده‌ی پنل «{username}»: {cancelled:,} تومان"
)
BF_SETTLEMENT_REMAINING = "\n⚠️ مانده‌ی بدهی: {remaining:,} تومان"
BF_SETTLEMENT_EXCESS = "\n💼 مبلغ اضافه ({excess:,} تومان) به کیف پول شما افزوده شد. موجودی: {balance:,} تومان"
BF_DEBT_WALLET_SETTLED = (
    "✅ بدهی پنل «{username}» با نرخ بلک‌فرایدی تسویه شد.\n"
    "💰 مبلغ پرداختی: {paid:,} تومان\n"
    "🧾 بدهی تسویه‌شده: {cancelled:,} تومان\n"
    "💼 موجودی کیف پول: {balance:,} تومان"
)
BF_INVOICE_WALLET_PAID = (
    "✅ فاکتور #{id} با نرخ بلک‌فرایدی پرداخت شد.\n"
    "💰 مبلغ پرداختی: {paid:,} تومان\n"
    "💼 موجودی کیف پول: {balance:,} تومان"
)
BF_SETTLEMENT_WALLET_NOTIFY_SUPERADMIN = (
    "🎁 تسویه‌ی بلک‌فرایدی از کیف پول\n\n"
    "▪️ مورد: {subject}\n"
    "👤 آیدی عددی: {telegram_id}\n"
    "💰 پرداختی: {paid:,} تومان\n"
    "🧾 مبلغ اصلی: {original:,} تومان"
)
BF_DRAIN_NOTE = "🎁 به‌دلیل دوره‌ی بلک‌فرایدی، بدهی شما با نرخ ویژه از کیف پول تسویه شد."

BF_FORECAST_BLOCK = (
    "\n\n🎁 <b>دوره‌ی تخفیف بلک‌فرایدی</b>\n"
    "در حال حاضر دوره‌ی تخفیف بلک‌فرایدی است. "
    "هر گیگابایت {price:,} تومان است و بسته‌های حجمی همراه با هدیه در دسترس شماست."
)
BF_FORECAST_DEBT = "\nبدهی‌های باز خود را هم می‌توانید در همین دوره با نرخ بلک‌فرایدی تسویه کنید."
BF_FORECAST_SAVING = " با این کار {saving:,} تومان صرفه‌جویی می‌کنید."
BF_MY_INVOICES_HINT = (
    "🎁 تا پایان بلک‌فرایدی می‌توانید این بدهی‌ها را با نرخ بلک‌فرایدی تسویه کنید "
    "و {saving:,} تومان کمتر بپردازید. پرداخت از دکمه‌های بالا با مبلغ کامل انجام می‌شود."
)

# ---- Black Friday: buying a new panel ----------------------------------------------
BF_MENU_INTRO_PUBLIC = (
    "🎁 <b>بلک‌فرایدی</b>\n"
    "━━━━━━━━━━━━━━━\n"
    "💰 قیمت هر گیگابایت: <b>{price:,g}</b> تومان\n"
    "{gift_note}\n"
    "مبلغ نهایی پس از انتخاب پنل مقصد، بر اساس قیمت همان پنل محاسبه می‌شود.\n"
    "حجم موردنظر خود را انتخاب نمایید:"
)
BF_ASK_TARGET = (
    "▪️ این حجم به کدام پنل اضافه شود؟\n"
    "یکی از پنل‌های خود را انتخاب کنید یا یک پنل جدید بخرید."
)
BTN_BF_NEW_PANEL = "🆕 پنل جدید"
BF_TARGET_PANEL_LABEL = "▪️ {username}"
BF_TARGET_PANEL_LABEL_NUMBERED = "▪️ {username} · پنل شماره {number}"
BF_ASK_NEW_SERVER = "🖥 پنل جدید روی کدام سرور ساخته شود؟"
BF_NEW_QUOTE = (
    "🎁 <b>فاکتور بلک‌فرایدی: پنل جدید</b>\n\n"
    "🆕 یک پنل جدید روی سرور <b>{server}</b> ساخته می‌شود.\n"
    "👤 نام کاربری: <b>{username}</b>\n"
    "📊 حجم خریداری‌شده: {paid_gb:g} گیگابایت\n"
    "{gift_line}"
    "📦 مجموع حجم پنل: {granted_gb:g} گیگابایت\n"
    "💰 مبلغ قابل پرداخت: <b>{total:,}</b> تومان\n"
    "{saving_line}\n"
    "روش پرداخت را انتخاب نمایید:"
)
BF_NEW_METHOD_CARD = "کارت به کارت"
BF_NEW_METHOD_WALLET = "کیف پول"
BF_NEW_PANEL_CAPTION = (
    "🎁 بلک‌فرایدی: درخواست پنل جدید #{id}\n"
    "👤 آیدی عددی: <code>{telegram_id}</code>\n"
    "🖥 سرور: {server}\n"
    "▪️ نام کاربری: {username}\n"
    "📊 حجم پرداختی: {paid_gb:g} گیگابایت\n"
    "🎁 حجم هدیه: {gift_gb:g} گیگابایت\n"
    "📦 مجموع حجم: {granted_gb:g} گیگابایت\n"
    "💰 مبلغ: {total:,} تومان\n"
    "💳 روش پرداخت: {method}"
)
BF_NEW_WALLET_SUBMITTED = (
    "✅ مبلغ {total:,} تومان از کیف پول شما کسر شد و درخواست پنل جدید شما ثبت شد.\n"
    "پنل پس از بررسی مدیریت ساخته می‌شود. اگر درخواست رد شود، مبلغ به کیف پول شما برمی‌گردد.\n"
    "💼 موجودی کیف پول: {balance:,} تومان"
)
BF_NEW_REQUEST_FAILED = (
    "⚠️ ثبت درخواست پنل جدید انجام نشد و مبلغی از کیف پول شما کسر نشد. "
    "لطفاً کمی بعد دوباره تلاش نمایید."
)
BF_NEW_REJECT_REFUND = (
    "\n💼 مبلغ {amount:,} تومان به کیف پول شما برگشت. موجودی: {balance:,} تومان"
)
BF_NEW_REJECT_REFUND_ADMIN = "\n💼 مبلغ {amount:,} تومان به کیف پول خریدار برگشت."
BF_NEW_REFUND_FAILED_ADMIN = (
    "⚠️ درخواست رد شد، اما برگشت {amount:,} تومان به کیف پول خریدار انجام نشد. "
    "لطفاً دستی بررسی کنید (آیدی عددی {telegram_id})."
)

BF_STATS_HEADER = "📊 <b>آمار بلک‌فرایدی</b>\n━━━━━━━━━━━━━━━\n"
BF_STATS_ACTIVE = "🟢 وضعیت: فعال تا {until}\n"
BF_STATS_INACTIVE = "⚪️ وضعیت: غیرفعال\n"
BF_STATS_NONE = "\nهنوز خریدی ثبت نشده است."
BF_STATS_PURCHASES = (
    "\n🛒 <b>خریدها</b>\n"
    "▪️ تعداد خرید: {count} از {buyers} خریدار\n"
    "📊 حجم پرداخت‌شده: {paid_gb:g} گیگابایت\n"
    "🎁 حجم هدیه: {gift_gb:g} گیگابایت\n"
    "💰 مبلغ خرید: {amount:,} تومان\n"
    "🏷 تخفیف نسبت به قیمت عادی: {discount:,} تومان\n"
)
BF_STATS_SETTLEMENTS = (
    "\n🧾 <b>تسویه‌ی بدهی با نرخ بلک‌فرایدی</b>\n"
    "▪️ تعداد: {count}\n"
    "💰 مبلغ دریافتی: {amount:,} تومان\n"
    "🏷 تخفیف داده‌شده: {discount:,} تومان\n"
)
BF_STATS_MONEY = (
    "\n💰 <b>دریافتی کل</b>\n"
    "💳 کارت به کارت: {card:,} تومان\n"
    "💼 کیف پول: {wallet:,} تومان\n"
    "🏷 جمع تخفیف: {discount:,} تومان\n"
)
BF_STATS_TOP_HEADER = "\n🏆 <b>پنج خریدار برتر</b>\n"
BF_STATS_TOP_LINE = "{rank}. {name} · {amount:,} تومان\n"


# ---------------------------------------------------------------------------
# Deleting a sales bot for good (service, database, site, backups)
# ---------------------------------------------------------------------------

BTN_DELETE_BOT = "🗑 حذف کامل ربات"
BTN_DELETE_BOT_WITH_BACKUP = "🗄 حذف + بکاپ نهایی"
BTN_DELETE_BOT_NO_BACKUP = "🗑 حذف بدون بکاپ"
BTN_DELETE_BOT_CANCEL = "❌ انصراف"
NO_BOTS_TO_DELETE = "هیچ رباتی به پنل وصل نیست."
ASK_PICK_BOT_TO_DELETE = "کدام ربات به‌طور کامل از سرور حذف شود؟"
CONFIRM_DELETE_BOT = (
    "⚠️ <b>حذف کامل {name}</b>\n"
    "دامنه: <code>{domain}</code>\n\n"
    "سرویس ربات، دیتابیس، سایت nginx، گواهی SSL و همه بکاپ‌هایش از سرور پاک می‌شود "
    "و ربات از پنل هم حذف می‌شود. <b>این کار برگشت ندارد.</b>\n\n"
    "با «حذف + بکاپ نهایی» اول یک بکاپ کامل در تلگرام برایتان فرستاده می‌شود "
    "(با bot-import برمی‌گردد)؛ اگر ارسالش نشود هیچ چیزی پاک نمی‌شود."
)
DELETE_BOT_RUNNING = "⏳ در حال حذف {name}… ممکن است چند دقیقه طول بکشد."
DELETE_BOT_DONE = "✅ <b>{name}</b> ({domain}) به‌طور کامل از سرور و پنل حذف شد."
DELETE_BOT_FAILED = "❌ حذف {name} انجام نشد و ربات سر جایش ماند:\n{error}"
DELETE_BOT_CANCELLED = "حذف لغو شد."
DELETE_BOT_GONE = "این ربات دیگر وجود ندارد."


# ---------------------------------------------------------------------------
# Suspending a sub-admin's users over late payment
# ---------------------------------------------------------------------------

BTN_SUSPEND_ADMIN = "⛔ قطع کاربران ساب‌ادمین"
BTN_UNSUSPEND_ADMIN = "✅ وصل کاربران ساب‌ادمین"
BTN_SUSPEND_CUSTOMER = "⛔ قطع کاربران"
BTN_SUSPEND_CONFIRM = "⛔ بله، همه را قطع کن"
BTN_UNSUSPEND_CONFIRM = "✅ بله، وصل کن"
BTN_SUSPEND_CANCEL = "❌ انصراف"
NO_ADMINS_TO_SUSPEND = "هیچ ساب‌ادمینی روی پنل مرزبان یا 3x-ui نیست."
ASK_PICK_ADMIN_TO_SUSPEND = "کاربران کدام ساب‌ادمین قطع شوند؟"
NO_SUSPENDED_ADMINS = "هیچ ساب‌ادمینی قطع نیست."
ASK_PICK_ADMIN_TO_UNSUSPEND = "کاربران کدام ساب‌ادمین دوباره وصل شوند؟"
SUSPEND_COUNTING = "⏳ در حال شمردن کاربران فعال {username}…"
CONFIRM_SUSPEND = (
    "⛔ <b>قطع کاربران {username}</b>\n"
    "پنل: {panel}\n"
    "کاربران فعال: <b>{count}</b>\n\n"
    "همه این کاربران غیرفعال می‌شوند و دیگر وصل نمی‌شوند. حجم و تاریخ‌شان دست نمی‌خورد "
    "و با «✅ وصل کاربران ساب‌ادمین» فقط همین‌ها دوباره فعال می‌شوند."
)
CONFIRM_UNSUSPEND = (
    "✅ <b>وصل کاربران {username}</b>\n"
    "قطع‌شده در: {when}\n"
    "کاربرانی که دوباره فعال می‌شوند: <b>{count}</b>"
)
SUSPEND_RUNNING = "⏳ در حال قطع کاربران {username}… ({done}/{total})"
UNSUSPEND_RUNNING = "⏳ در حال وصل کاربران {username}… ({done}/{total})"
SUSPEND_DONE = (
    "⛔ کاربران <b>{username}</b> قطع شدند.\n"
    "قطع‌شده: {done}\nناموفق: {failed}"
)
UNSUSPEND_DONE = (
    "✅ کاربران <b>{username}</b> دوباره وصل شدند.\n"
    "وصل‌شده: {done}\nحذف‌شده یا پیدا نشد: {skipped}\nناموفق: {failed}"
)
UNSUSPEND_PARTIAL = "\nکاربران ناموفق ثبت مانده‌اند؛ دوباره «✅ وصل کاربران ساب‌ادمین» را بزنید."
SUSPEND_FAILED = "❌ قطع کاربران {username} انجام نشد:\n{error}"
UNSUSPEND_FAILED = "❌ وصل کاربران {username} انجام نشد:\n{error}"
SUSPEND_NOTHING = "کاربر فعالی برای {username} پیدا نشد؛ چیزی قطع نشد."
SUSPEND_CANCELLED = "لغو شد."
SUSPEND_ADMIN_NOTICE = (
    "⛔ <b>کاربران پنل {username} به‌دلیل تأخیر در پرداخت موقتاً قطع شدند.</b>\n"
    "بعد از پرداخت بدهی، کاربران دوباره وصل می‌شوند."
)
UNSUSPEND_ADMIN_NOTICE = "✅ کاربران پنل <b>{username}</b> دوباره وصل شدند."


# ---------------------------------------------------------------------------
# Invoices and the profit report
# ---------------------------------------------------------------------------

INVOICE_PANEL_HAS_DEBT = (
    "⚠️ پنل <b>{username}</b> همین الان <b>{debt:,}</b> تومان بدهی اعتباری (خرید با تأخیر) دارد.\n"
    "خریدهای اعتباری همان روز خرید جزو فروش حساب شده‌اند؛ اگر فاکتور #{id} برای تسویه "
    "همین بدهی است، در سود <b>دو بار</b> حساب می‌شود.\n"
    "برای تسویه بدهی فاکتور نزنید: مشتری از «پرداخت بدهی» می‌پردازد، یا شما روی کارت بدهی "
    "«پرداخت شد» را بزنید. اگر این فاکتور برای همان بدهی است، از «فاکتورها و بدهی‌ها» حذفش کنید."
)


# ---------------------------------------------------------------------------
# «ادمین ویژه»: billed for real usage
# ---------------------------------------------------------------------------

METERED_INVOICE_DESCRIPTION = (
    "مصرف واقعی پنل {username} ({period})\n"
    "مصرف این دوره: {used:.2f} گیگابایت\n"
    "از حجم پیش‌خرید: {covered:.2f} گیگابایت\n"
    "حجم قابل پرداخت: {payable:.2f} گیگابایت"
)
METERED_FINAL_PERIOD = "تسویه نهایی"
METERED_COUNTER_RESET = (
    "⚠️ شمارنده مصرف مرزبان برای <b>{username}</b> صفر شده بود (ریست مصرف ادمین). "
    "مصرف قبلی حفظ شد و چیزی دو بار حساب نمی‌شود."
)
METERED_SETTLE_DEFERRED = (
    "⏳ تسویه مصرفی <b>{username}</b> انجام نشد و بعداً دوباره امتحان می‌شود:\n{error}"
)
METERED_SETTLED_SUPERADMIN = (
    "⚡ فاکتور مصرف واقعی <b>{username}</b> (#{id})\n"
    "مصرف: {used:.2f} گیگ · از پیش‌خرید: {covered:.2f} گیگ\n"
    "قابل پرداخت: {payable:.2f} گیگ · مبلغ: {amount:,} تومان{note}"
)
METERED_SETTLED_NO_INVOICE = (
    "⚡ <b>{username}</b>: مصرف این هفته {used:.2f} گیگ، {covered:.2f} گیگ از پیش‌خرید کم شد؛ فاکتوری لازم نبود."
)
METERED_NOT_DELIVERED = "\n⚠️ پیام فاکتور به مشتری نرسید."
METERED_NO_TOPUP = (
    "⚡ پنل <b>{username}</b> «مصرفی» است: لازم نیست حجم بخرید.\n"
    "هر هفته فقط برای حجمی که کاربرانتان واقعاً مصرف کرده‌اند فاکتور می‌آید."
)
METERED_NO_OTHER_MODE = (
    "⚡ <b>{username}</b> «ادمین ویژه» (مصرفی) است. اول از «⚡ ادمین ویژه (مصرفی)» خاموشش کنید."
)
BTN_METERED_ADMIN = "⚡ ادمین ویژه (مصرفی)"
BTN_METERED_ON = "⚡ بله، ویژه کن"
BTN_METERED_OFF = "↩️ بله، به حالت عادی برگردان"
BTN_METERED_CANCEL = "❌ انصراف"
ASK_PICK_METERED_ADMIN = (
    "کدام ساب‌ادمین؟ (✅ یعنی همین الان ویژه/مصرفی است)\n"
    "ادمین ویژه حجم نمی‌خرد؛ هر جمعه برای مصرف واقعی کاربرانش (از مرزبان) فاکتور می‌گیرد."
)
NO_METERED_CANDIDATES = "هیچ ساب‌ادمین فعالی روی پنل مرزبان نیست."
METERED_READING = "⏳ در حال خواندن مصرف از مرزبان…"
CONFIRM_METERED_ON = (
    "⚡ <b>ویژه‌کردن {username}</b>\n\n"
    "شمارنده مصرف فعلی مرزبان: {counter_gb:.2f} گیگ (از اینجا به بعد حساب می‌شود)\n"
    "حجم باقی‌مانده کاربران فعلی (قبلاً پرداخت شده): {credit_gb:.2f} گیگ\n"
    "موجودی پیش‌خرید پنل: {balance_gb:.2f} گیگ\n"
    "مصرف اول از این دو کم می‌شود و فقط بیشتر از آن فاکتور می‌شود.\n\n"
    "• ساخت و تمدید کاربر دیگر محدود و از موجودی کم نمی‌شود\n"
    "• هر جمعه فاکتور مصرف واقعی هفته با قیمت هر گیگ همین پنل می‌آید\n"
    "• فاکتور، قفل پنل و سود دقیقاً مثل بقیه است\n"
    "• خرید حجم در ربات برایش بسته می‌شود"
)
CONFIRM_METERED_OFF = (
    "↩️ <b>برگرداندن {username} به حالت عادی</b>\n\n"
    "مصرف فاکتورنشده: {delta_gb:.2f} گیگ (از اعتبار/پیش‌خرید: {covered_gb:.2f} گیگ)\n"
    "حجم باقی‌مانده کاربران فعلی: {outstanding_gb:.2f} گیگ — در حالت عادی باید پرداخت‌شده باشد\n"
    "فاکتور نهایی: {billable_gb:.2f} گیگ — {amount:,} تومان\n"
    "موجودی پنل بعد از برگشت: {balance_gb:.2f} گیگ\n\n"
    "فاکتور نهایی همین الان صادر می‌شود و پنل به حالت عادی (خرید حجم) برمی‌گردد."
)
METERED_ON_DONE = "✅ <b>{username}</b> ویژه (مصرفی) شد. شروع از {counter_gb:.2f} گیگ."
METERED_OFF_DONE = "✅ <b>{username}</b> به حالت عادی برگشت.{invoice_line}"
METERED_OFF_INVOICE_LINE = "\nفاکتور نهایی #{id}: {amount:,} تومان{note}"
METERED_FAILED = "❌ انجام نشد و چیزی تغییر نکرد:\n{error}"
METERED_CANCELLED = "لغو شد."
METERED_ON_ADMIN_NOTICE = (
    "⚡ پنل <b>{username}</b> از این لحظه «مصرفی» است.\n"
    "دیگر لازم نیست حجم بخرید؛ هر جمعه فقط برای مصرف واقعی کاربرانتان فاکتور می‌آید."
)
METERED_OFF_ADMIN_NOTICE = (
    "↩️ پنل <b>{username}</b> به حالت عادی برگشت؛ از این به بعد برای ساخت کاربر حجم لازم است."
)
METERED_INVOICE_BUYBACK = (
    "\nحجم باقی‌مانده کاربران فعلی (برای برگشت به حالت عادی): {gb:.2f} گیگابایت"
)


# --- Infrastructure monitoring (alerts to the superadmins) -------------------
# Titles double as the event titles the monitoring page shows.
MON_TITLES = {
    "agent_offline": "قطع ارتباط عامل سرور",
    "cpu_high": "مصرف بالای CPU",
    "cpu_pressure": "فشار روی CPU",
    "mem_low": "حافظه آزاد کم است",
    "mem_pressure": "فشار روی حافظه",
    "swap_thrash": "فعالیت شدید Swap",
    "no_swap": "سرور Swap ندارد",
    "oom_kill": "کشته شدن پردازه توسط OOM",
    "disk_full": "پر شدن دیسک",
    "disk_growth": "رشد سریع مصرف دیسک",
    "net_errors": "خطای شبکه",
    "traffic_discrepancy": "اختلاف مصرف شبکه با ترافیک سرور",
    "tcp_retrans": "ارسال مجدد بالای TCP",
    "conntrack": "جدول Conntrack رو به پر شدن است",
    "container_down": "کانتینر متوقف شد",
    "container_restart": "راه‌اندازی مجدد مکرر کانتینر",
    "container_oom": "کانتینر به‌دلیل کمبود حافظه کشته شد",
    "service_failed": "سرویس از کار افتاد",
    "check_failed": "بررسی سلامت ناموفق",
    "node_down": "نود مرزبان قطع است",
    "cert_expiry": "انقضای گواهی",
    "reboot_detected": "راه‌اندازی مجدد سرور",
    "agent_version": "نسخه عامل تغییر کرد",
    "panel_gap": "وقفه در دریافت اطلاعات سرورها توسط پنل",
}
MON_SEVERITY_FA = {"info": "اطلاع", "warning": "هشدار", "critical": "بحرانی"}
MON_SEVERITY_ICON = {"info": "ℹ️", "warning": "⚠️", "critical": "🚨"}
MON_ALERT = (
    "{icon} <b>{title}</b>\n"
    "سرور: <b>{server}</b>\n"
    "شدت: {severity}\n"
    "{detail}"
)
MON_RECOVERED = "✅ <b>{title}</b> برطرف شد\nسرور: <b>{server}</b>"


# ---- channel reminder after top-up ----------------------------------------
BTN_TOGGLE_CHANNEL_REMINDER = "📣 روشن/خاموش‌کردن یادآوری عضویت کانال"
CHANNEL_REMINDER_TEXT = (
    "📣 <b>یک پیشنهاد کوچک</b>\n\n"
    "شما هنوز عضو کانال {channel} نیستید.\n"
    "کدهای تخفیف، تخفیف‌های مناسبتی و اخبار سرویس اول در کانال اعلام می‌شوند؛ "
    "پیشنهاد می‌کنیم عضو شوید تا چیزی را از دست ندهید."
)
CHANNEL_REMINDER_ON = (
    "یادآوری عضویت کانال فعال شد ✅\n"
    "بعد از هر شارژ پنل، به ساب‌ادمین‌هایی که عضو {channel} نیستند یادآوری ارسال می‌شود "
    "(مستقل از جوین اجباری)."
)
CHANNEL_REMINDER_ON_NO_CHANNEL = (
    "یادآوری عضویت کانال فعال شد ✅\n"
    "⚠️ هنوز کانالی تنظیم نشده؛ تا وقتی با «📢 تنظیم کانال جوین اجباری» کانال را تعیین نکنید، "
    "یادآوری ارسال نمی‌شود."
)
CHANNEL_REMINDER_OFF = "یادآوری عضویت کانال غیرفعال شد 🚫"


# ---- on-hold users that never connected ------------------------------------
ONHOLD_WARNING = (
    "⏳ <b>هشدار حذف خودکار</b>\n\n"
    "کاربر <b>{username}</b> هنوز وصل نشده و <b>{days_left} روز</b> دیگر خودکار حذف می‌شود "
    "و حجمش برمی‌گردد.\n"
    "اگر نمی‌خواهید حذف شود، از کاربر بخواهید یک‌بار متصل شود."
)
ONHOLD_DELETED = (
    "🗑 کاربر <b>{username}</b> چون {days} روز از ساخت او گذشت و هنوز وصل نشده بود، خودکار حذف شد.\n"
    "💾 حجم <b>{gb:.2f} گیگابایت</b> به موجودی پنل شما برگشت."
)
ONHOLD_DELETED_NO_RETURN = (
    "🗑 کاربر <b>{username}</b> چون {days} روز از ساخت او گذشت و هنوز وصل نشده بود، خودکار حذف شد."
)


# ---- «نماینده» (reseller) tier ------------------------------------------------
BTN_GRANT_RESELLER = "🤝 دادن نمایندگی"
BTN_RESELLERS = "👥 نماینده‌ها"

RS_PICK_ADMIN = (
    "🤝 <b>دادن نمایندگی</b>\n\n"
    "کدام ساب‌ادمین نماینده شود؟ نماینده می‌تواند ساب‌ادمین‌های خودش را بسازد، حجم بدهد، "
    "قفل/باز کند و ظاهر پنل را برند خودش کند. حجمی که می‌دهد هر جمعه به‌صورت یک فاکتور از او گرفته می‌شود."
)
RS_NO_CANDIDATES = "هیچ ساب‌ادمین فعالی روی پنل مرزبان نیست که بتواند نماینده شود."
RS_PICK_PANELS = (
    "🗄 <b>{username}</b> روی کدام پنل‌ها ساب‌ادمین بسازد؟\n"
    "پنل خودش از قبل انتخاب شده؛ با زدن هر پنل آن را روشن/خاموش کنید و «ادامه» را بزنید."
)
RS_PANELS_NONE = "⚠️ حداقل یک پنل را انتخاب کنید."
RS_ASK_BOT = "🤖 ربات مدیریت شارژ هم می‌خواهد یا فقط ارتقای پنل؟"
RS_ASK_TOKEN = (
    "🔑 توکن ربات را از @BotFather بفرستید.\n"
    "ربات جدیدی باشد که جای دیگری استفاده نمی‌شود."
)
RS_TOKEN_CHECKING = "⏳ در حال بررسی توکن…"
RS_WORKING = "⏳ در حال انجام…"
RS_TOKEN_BAD = "⚠️ {error}\nتوکن درست را بفرستید یا انصراف بزنید."
RS_TOKEN_IN_USE = "⚠️ این توکن برای نماینده دیگری ثبت شده است."
RS_GRANTED = (
    "✅ <b>{username}</b> نماینده شد.\n\n"
    "برند: {brand}\n"
    "پنل‌ها: {panels}\n"
    "{bot_line}"
    "لینک ورود اختصاصی:\n{links}"
)
RS_BOT_LINE_ON = "ربات: @{bot} (روشن)\n"
RS_BOT_LINE_OFF = "ربات: ندارد\n"
RS_REVOKED = (
    "✅ نمایندگی <b>{username}</b> لغو شد.\n"
    "ساب‌ادمین‌هایش ({count}) به شما برگشتند؛ ربات خاموش شد و سابقه حجم‌ها و فاکتورها می‌ماند."
)
RS_NONE_YET = "هنوز نماینده‌ای ندارید. با «🤝 دادن نمایندگی» شروع کنید."
RS_LIST_TITLE = "👥 <b>نماینده‌ها</b> ({count}) — یکی را انتخاب کنید:"
# Appended to RS_DETAIL: where this reseller sits in the tree and what its
# all descendant admins and this reseller's own direct grants.
RS_DETAIL_TREE = (
    "🌳 سطح {level}{parent}\n"
    "👥 کل زیرمجموعه: {admins} ادمین · حجم واگذارشدهٔ مستقیم: {gb:.2f} گیگ"
)
RS_DETAIL_PARENT = " · زیرمجموعهٔ {parent}"
RS_ONLY_LEVEL_ONE_BOT = "ربات فقط برای نمایندهٔ سطح یک ساخته می‌شود."
RS_DETAIL = (
    "🤝 <b>{username}</b>\n"
    "برند: {brand} · تم: {theme}\n"
    "ساب‌ادمین‌ها: {members}\n"
    "پنل‌ها: {panels}\n"
    "ربات: {bot}\n"
    "حجم فاکتورنشده: {pending_gb:.2f} گیگ\n"
    "لینک ورود:\n{links}"
)
RS_BOT_ON = "@{bot} (روشن)"
RS_BOT_NONE = "ندارد"
RS_MEMBERS_TITLE = "👥 ساب‌ادمین‌های <b>{username}</b> ({count}) — برای جداکردن، روی نام بزنید:"
RS_MEMBERS_NONE = "👥 <b>{username}</b> هنوز ساب‌ادمینی ندارد."
RS_ATTACH_PICK = "کدام ساب‌ادمین به <b>{username}</b> وصل شود؟"
RS_ATTACH_NONE = "ساب‌ادمین آزادی برای وصل‌کردن نیست."
RS_ATTACHED = "✅ <b>{member}</b> به <b>{username}</b> وصل شد."
RS_ATTACH_WEEKLY_CONFIRM = (
    "⚠️ انتقال پنل <b>{member}</b> به نمایندگی <b>{username}</b>\n"
    "حالت هفتگی فعلی: {weekly_mode}\n"
    "حجم و بدهی قبلی نزد MIT حفظ می‌شود. خرید اعتباری مستقیم متوقف می‌شود و شارژ بعدی از طریق نماینده انجام می‌گیرد.\n"
    "بدهی فعلی: {debt:,} تومان · فاکتورهای باز: {invoices:,} تومان\n"
    "تأیید می‌کنید؟"
)
BTN_RS_ATTACH_CONFIRM = "✅ بله، انتقال را تأیید می‌کنم"
BTN_RS_ATTACH_CANCEL = "❌ لغو انتقال"
RS_DETACHED = "✅ <b>{member}</b> از <b>{username}</b> جدا شد و به شما برگشت."
RS_PANELS_SAVED = "✅ پنل‌های <b>{username}</b>: {panels}"
RS_TOKEN_SAVED = "✅ ربات <b>{username}</b> روی @{bot} تنظیم شد."
RS_BOT_REMOVED = "✅ ربات <b>{username}</b> حذف شد."
RS_REVOKE_CONFIRM = (
    "⛔ لغو نمایندگی <b>{username}</b>؟\n"
    "ساب‌ادمین‌هایش ({count}) به شما برمی‌گردند، ربات خاموش می‌شود. "
    "سابقه حجم و فاکتورها می‌ماند."
)
RS_GONE = "این نماینده دیگر وجود ندارد."
RS_CANCELLED = "لغو شد."
RS_FAILED = "❌ انجام نشد: {error}"
# Sent to every superadmin, in the main bot, whenever a reseller creates a member
# (all values are HTML-escaped by the sender).
RESELLER_MEMBER_CREATED_NOTICE = (
    "🆕 نماینده‌ی {reseller} یک ادمین جدید ساخت\n"
    "👤 نام کاربری: <code>{username}</code>\n"
    "🔑 رمز عبور: <code>{password}</code>\n"
    "🗄 پنل: {panel}\n"
    "📊 حجم اولیه: {gb} گیگابایت"
)
RESELLER_APPOINTED_NOTICE = (
    "🤝 <b>{username}</b> توسط {parent} به نماینده تبدیل شد."
)
BTN_RS_BOT_YES = "🤖 با ربات مدیریت شارژ"
BTN_RS_BOT_NO = "فقط ارتقای پنل"
BTN_RS_CONTINUE = "✅ ادامه"
BTN_RS_MEMBERS = "👥 ساب‌ادمین‌ها"
BTN_RS_PANELS = "🗄 پنل‌ها"
BTN_RS_TOKEN = "🔑 توکن ربات"
BTN_RS_REMOVE_BOT = "🗑 حذف ربات"
BTN_RS_REVOKE = "⛔ لغو نمایندگی"
BTN_RS_REVOKE_YES = "⛔ بله، لغو کن"
BTN_RS_ATTACH = "➕ وصل‌کردن ساب‌ادمین"
BTN_RS_BACK = "🔙 بازگشت"
BTN_RS_PREV = "◀️ قبلی"
BTN_RS_NEXT = "بعدی ▶️"
RS_ERROR_FA = {
    "invalid": "ورودی معتبر نیست",
    "forbidden": "اجازه این کار را ندارید",
    "not_found": "پیدا نشد",
    "conflict": "با وضعیت فعلی جور نیست",
    "upstream": "ارتباط با مرزبان/تلگرام برقرار نشد",
    "insufficient": "حجم کافی نیست",
}
# The same refusal with the amount: shown instead of the line above.
RS_INSUFFICIENT = "⚠️ حجم کافی نیست؛ <b>{gb:.2f}</b> گیگابایت کم دارید. بعد از افزودن حجم، دوباره تلاش کنید."
# A purchase that waits only because the reseller's own balance is short.
RS_SALE_SHORT_OWNER = (
    "⚠️ خرید <b>#{id}</b> با واگذاری <b>{gb:.2f}</b> گیگ انجام نشد؛ "
    "<b>{missing:.2f}</b> گیگ تا موجودی لازم فاصله دارید. "
    "بعد از افزودن حجم، دوباره «تأیید» را بزنید."
)
RS_MEMBER_NO_CREDIT = (
    "🤝 <b>{username}</b> ساب‌ادمین یک نماینده است؛ پرداخت با تأخیر/مصرفی برایش روشن نمی‌شود. "
    "اول از نماینده جدایش کنید."
)

# Main bot, for a member whose reseller has a bot of their own.
RS_USE_RESELLER_BOT = "برای شارژ از ربات @{bot} استفاده کنید."
# Main bot, for a member whose own reseller is under another reseller: their
# volume comes down the chain, never from here.
RS_ASK_OWN_RESELLER = (
    "این پنل زیرمجموعهٔ نماینده است و شارژ آن از طریق نماینده انجام می‌شود.\n"
    "برای دریافت حجم با نماینده‌ی خود در تماس باشید."
)

# Weekly invoice for the GB a reseller handed out.
RESELLER_INVOICE_DESCRIPTION = (
    "حجم تحویل‌شده به ساب‌ادمین‌ها — هفته {period}: {gb:.2f} گیگابایت × {price:,} تومان"
)
RESELLER_INVOICE_VOLUME_LINE = "📦 حجم تحویل‌شده به ساب‌ادمین‌ها: {gb:.2f} گیگابایت (حجم تازه‌ای اضافه نمی‌شود)\n"
RESELLER_BILLED_SUPERADMIN = (
    "🤝 فاکتور نماینده <b>{username}</b> (#{id})\n"
    "حجم تحویل‌شده: {gb:.2f} گیگ · مبلغ: {amount:,} تومان{note}"
)
RESELLER_BILL_NOT_DELIVERED = "\n⚠️ پیام فاکتور به نماینده نرسید."
RESELLER_BILL_SKIPPED = "🤝 فاکتور نماینده <b>{username}</b> صادر نشد: {note}"
RESELLER_BILL_FAILED = "🤝 صدور فاکتور نماینده <b>{username}</b> با خطا روبه‌رو شد؛ هفته بعد دوباره تلاش می‌شود."
RESELLER_BILL_NO_TELEGRAM = "آیدی تلگرام او ثبت نشده است."
RESELLER_BILL_NO_PRICE = "قیمت هر گیگ او تعیین نشده است."


# ---- A reseller's own top-up bot (backend/bot/reseller_bots) -----------------
# Neutral copy: it carries {brand} (the reseller's brand name, already escaped),
# never MIT's. Labels are BTN_* so the dashboard's copy editor leaves them alone.

# Reply-keyboard labels, member menu
BTN_RB_TOPUP = "💳 شارژ حجم"
BTN_RB_MY_PANELS = "📊 پنل‌های من"
BTN_RB_PASSWORD = "🔑 تغییر رمز"
BTN_RB_REQUEST_BOT = "🤖 درخواست ربات فروش"
BTN_RB_SUPPORT = "☎️ پشتیبانی"
# Reply-keyboard label of the guest menu (a stranger) and of the member menu
BTN_RB_BUY = "🛒 خرید پنل جدید"
# Reply-keyboard labels, owner menu
BTN_RB_RECEIPTS = "🧾 رسیدهای در انتظار"
BTN_RB_SALES = "🛍 خریدهای در انتظار"
BTN_RB_MEMBERS = "👥 ادمین‌ها"
BTN_RB_CODES = "🏷 کدهای تخفیف"
BTN_RB_SETTINGS = "⚙️ تنظیمات"
BTN_RB_OCCASION = "🎉 مناسبت"
BTN_RB_BOT_REQUESTS = "🤖 درخواست‌های ربات"
# The discount-code step
BTN_RB_NO_CODE = "⏭ بدون کد تخفیف"
# Inline buttons
BTN_RB_APPROVE = "✅ تأیید"
BTN_RB_REJECT = "❌ رد"
BTN_RB_SALE_SKIP = "⏭ بدون دلیل"
BTN_RB_GRANT = "➕ افزایش حجم"
BTN_RB_LOCK = "🔒 قفل"
BTN_RB_UNLOCK = "🔓 باز کردن قفل"
BTN_RB_ENABLE = "▶️ فعال‌سازی"
BTN_RB_DISABLE = "⏸ غیرفعال‌سازی"
BTN_RB_DELETE = "🗑 حذف"
BTN_RB_ADD_CODE = "➕ کد جدید"
BTN_RB_SET_CARD = "💳 شماره کارت"
BTN_RB_SET_HOLDER = "👤 نام صاحب کارت"
BTN_RB_SET_MIN = "⬇️ حداقل گیگ"
BTN_RB_SET_MAX = "⬆️ حداکثر گیگ"
BTN_RB_SET_PRICE = "💰 قیمت هر گیگ"
BTN_RB_OCCASION_ON = "🎉 روشن کردن مناسبت‌ها"
BTN_RB_OCCASION_OFF = "⏹ خاموش کردن مناسبت‌ها"

# Everyone
RB_WELCOME_MEMBER = (
    "سلام {name} 👋\n"
    "به ربات <b>{brand}</b> خوش آمدید.\n"
    "از منوی زیر یکی را انتخاب کنید."
)
RB_WELCOME_OWNER = (
    "سلام {name} 👋\n"
    "این ربات مدیریت شارژ <b>{brand}</b> است؛ رسیدها، ادمین‌ها، کدهای تخفیف و تنظیمات اینجا هستند.\n"
    "از منوی زیر یکی را انتخاب کنید."
)
RB_FALLBACK = "از منوی زیر یکی از گزینه‌های ربات <b>{brand}</b> را انتخاب کنید."
RB_CANCELLED = "لغو شد."
RB_WORKING = "⏳ در حال انجام…"
RB_DONE = "✅ انجام شد"
RB_PANEL_GONE = "⚠️ این پنل دیگر به حساب شما وصل نیست."
RB_NOT_A_PHOTO = "⚠️ فایل ارسالی تصویر نیست. لطفاً تصویر رسید را ارسال کنید."
RB_STRAY_PHOTO = (
    "🖼 تصویر دریافت شد، اما درخواست شارژ بازی ندارید.\n"
    "اگر این رسید پرداخت است، اول «💳 شارژ حجم» را بزنید و پس از نمایش شماره کارت، رسید را بفرستید."
)

# Member: panels
RB_NO_PANELS = "ℹ️ هیچ پنلی به حساب شما وصل نیست."
RB_PANELS_HEADER = "▪️ پنل‌های شما:\n\n"
RB_PANEL_LINE = (
    "▫️ <b>{username}</b>\n"
    "   🗄 سرور: {panel}\n"
    "   📊 باقی‌مانده: {remaining_gb:.2f} از {initial_gb:.2f} گیگابایت\n"
    "   {expiry}\n"
    "   وضعیت: {status}\n\n"
)
RB_STATUS_ACTIVE = "✅ فعال"
RB_STATUS_DISABLED = "⏸ غیرفعال"
RB_STATUS_LOCKED = "🔒 قفل"
RB_CHOOSE_PANEL = "کدام پنل؟"

# Member: support
RB_SUPPORT_TEXT = (
    "☎️ <b>پشتیبانی {brand}</b>\n\n"
    "برای ارتباط با پشتیبانی پیام بدهید:\n"
    "👉 {contact}\n\n"
    "🆔 آیدی عددی شما: <code>{user_id}</code>"
)
RB_SUPPORT_NONE = "☎️ برای پشتیبانی با مدیر {brand} در ارتباط باشید."

# Member: top-up
RB_TOPUP_NOT_READY = "⚠️ شارژ از این ربات هنوز راه‌اندازی نشده است. با مدیر {brand} در ارتباط باشید."
RB_ASK_AMOUNT = (
    "💳 <b>شارژ حجم پنل {username}</b>\n\n"
    "چند گیگابایت می‌خواهید؟ (از {min_gb:g} تا {max_gb:g} گیگ)\n"
    "قیمت هر گیگابایت: {price} تومان"
)
RB_AMOUNT_INVALID = "⚠️ یک عدد معتبر بفرستید؛ مثلاً 200."
RB_AMOUNT_BELOW = "⚠️ حداقل مقدار خرید {min_gb:g} گیگابایت است."
RB_AMOUNT_ABOVE = "⚠️ حداکثر مقدار خرید {max_gb:g} گیگابایت است."
RB_ASK_CODE = "🏷 اگر کد تخفیف دارید بفرستید، وگرنه «بدون کد تخفیف» را بزنید."
RB_CODE_INVALID = "⚠️ این کد تخفیف معتبر نیست. کد دیگری بفرستید یا «بدون کد تخفیف» را بزنید."
RB_CARD_INSTRUCTIONS = (
    "💳 لطفاً مبلغ <b>{price:,}</b> تومان را برای <b>{gb:g}</b> گیگابایت به شماره کارت زیر واریز کنید:\n\n"
    "<code>{card_number}</code>\n"
    "{holder_line}"
    "{discount_line}"
)
RB_HOLDER_LINE = "به نام: {holder}\n"
RB_DISCOUNT_LINE = "🏷 کد {code}: {percent}٪ تخفیف (قیمت بدون کد: {list_amount:,} تومان)\n"
RB_RECEIPT_SUBMITTED = "⏳ رسید شما ثبت شد و برای بررسی فرستاده شد. نتیجه همین‌جا به شما اطلاع داده می‌شود."
RB_TOO_MANY_PENDING = "⚠️ شما {limit} رسید در انتظار بررسی دارید. تا بررسی آن‌ها رسید تازه نفرستید."

# Member: password
RB_ASK_CURRENT_PASSWORD = "🔑 رمز فعلی پنل <b>{username}</b> را بفرستید:"
RB_ASK_NEW_PASSWORD = "🔑 رمز جدید را بفرستید (۸ تا ۱۰۰ نویسه انگلیسی، شامل حرف و عدد، بدون فاصله):"
RB_PASSWORD_EMPTY = "⚠️ رمز عبور نمی‌تواند خالی باشد."
RB_PASSWORD_WEAK = "⚠️ رمز باید ۸ تا ۱۰۰ نویسه انگلیسی و شامل حداقل یک حرف و یک عدد باشد؛ فاصله مجاز نیست. دوباره بفرستید."
RB_PASSWORD_WRONG = "🚫 رمز فعلی نادرست است. تغییری انجام نشد."
RB_PASSWORD_FAILED = "⚠️ تغییر رمز انجام نشد: {error}"
RB_PASSWORD_DONE = "✅ رمز پنل <b>{username}</b> تغییر کرد."

# Member: mit-seller bot request (two stages: the reseller, then the superadmin)
RB_BOTREQ_SENT = "📨 درخواست شما برای مدیر {brand} فرستاده شد. پس از تأیید ایشان به پشتیبانی می‌رسد."
RB_BOTREQ_PENDING = "⚠️ شما هم‌اکنون یک درخواست ربات باز دارید."
RB_BOTREQ_REVIEW = (
    "📨 <b>درخواست ربات فروش</b>\n\n"
    "از: {name}\n"
    "آیدی: <code>{telegram_id}</code>"
)
RB_BOTREQ_VIA_PANEL = "\n\nبرای تأیید یا رد، به بخش «مدیریت ادمین‌هایم» در پنل بروید."
RB_BOTREQ_FORWARDED = "✅ درخواست ربات شما تأیید شد و برای ساخت به پشتیبانی رسید."
RB_BOTREQ_ESCALATED = "✅ درخواست ربات شما تأیید شد و برای بررسی به نماینده‌ی بالاتر فرستاده شد."
RB_BOTREQ_REJECTED = "❌ درخواست ربات شما رد شد."

# Owner: receipts
RB_NO_RECEIPTS = "✅ رسیدی در انتظار بررسی نیست."
RB_RECEIPTS_HEADER = "🧾 رسیدهای در انتظار: {shown} از {total}"
RB_RECEIPT_CAPTION = (
    "🧾 <b>رسید شارژ #{id}</b>\n"
    "▪️ پنل: <code>{username}</code>\n"
    "🆔 آیدی عددی: <code>{telegram_id}</code>\n"
    "📊 حجم: {gb:g} گیگابایت\n"
    "💰 مبلغ: {amount:,} تومان{code_line}"
)
RB_RECEIPT_CODE_LINE = "\n🏷 کد تخفیف: {code}"
RB_RECEIPT_NO_PHOTO = "\n\n(تصویر رسید در دسترس نیست.)"
RB_RECEIPT_GONE = "⚠️ این رسید پیدا نشد."
RB_RECEIPT_ALREADY = "ℹ️ این رسید قبلاً بررسی شده است."
RB_APPROVED_TOAST = "✅ تأیید شد"
RB_REJECTED_TOAST = "❌ رد شد"
RB_APPROVED_OWNER = (
    "✅ رسید #{id} تأیید شد: {gb:g} گیگابایت به <b>{username}</b> اضافه شد (موجودی: {new_gb:.2f} گیگ)."
)
RB_APPROVED_MEMBER = (
    "✅ شارژ شما تأیید شد.\n"
    "{gb:g} گیگابایت به پنل <b>{username}</b> اضافه شد (موجودی: {new_gb:.2f} گیگابایت)."
)
RB_REJECTED_MEMBER = "❌ رسید #{id} شما توسط {brand} رد شد. اگر پرداخت کرده‌اید، با پشتیبانی تماس بگیرید."

# Owner: members
RB_NO_MEMBERS = "ℹ️ هنوز ادمینی ندارید."
RB_MEMBERS_TITLE = "👥 ادمین‌های شما ({count}) — یکی را انتخاب کنید:"
RB_MEMBER_DETAIL = (
    "👤 <b>{username}</b>\n"
    "🗄 سرور: {panel}\n"
    "📊 باقی‌مانده: {remaining_gb:.2f} از {initial_gb:.2f} گیگابایت\n"
    "وضعیت: {status}"
)
RB_MEMBER_GONE = "⚠️ این ادمین پیدا نشد."
RB_ASK_GRANT_GB = "➕ چند گیگابایت به <b>{username}</b> اضافه شود؟"
RB_GRANT_INVALID = "⚠️ یک عدد معتبر بفرستید؛ مثلاً 50."
RB_GRANTED_OWNER = "✅ {gb:g} گیگابایت به <b>{username}</b> اضافه شد (موجودی: {new_gb:.2f} گیگ)."
RB_GRANTED_MEMBER = "➕ {gb:g} گیگابایت به پنل <b>{username}</b> اضافه شد (موجودی: {new_gb:.2f} گیگابایت)."

# Owner: discount codes
RB_NO_CODES = "🏷 هنوز کد تخفیفی ندارید."
RB_CODES_TITLE = "🏷 کدهای تخفیف شما ({count}):"
RB_CODE_DETAIL = "🏷 <b>{code}</b>\nتخفیف: {percent}٪\nتعداد استفاده: {uses}\nوضعیت: {state}"
RB_CODE_ON = "✅ فعال"
RB_CODE_OFF = "⏸ غیرفعال"
RB_CODE_GONE = "⚠️ این کد پیدا نشد."
RB_ASK_CODE_NAME = "🏷 کد جدید را بفرستید (۳ تا ۲۴ نویسه: حروف انگلیسی، عدد، _ و -):"
RB_CODE_NAME_INVALID = "⚠️ کد باید ۳ تا ۲۴ نویسه از حروف انگلیسی، عدد، _ و - باشد."
RB_ASK_CODE_PERCENT = "🏷 چند درصد تخفیف برای <b>{code}</b>؟ (عدد صحیح ۱ تا ۹۰)"
RB_CODE_PERCENT_INVALID = "⚠️ یک عدد صحیح از ۱ تا ۹۰ بفرستید."
RB_CODE_ADDED = "✅ کد <b>{code}</b> با {percent}٪ تخفیف ساخته شد."

# Owner: settings
RB_SETTINGS_TEXT = (
    "⚙️ <b>تنظیمات شارژ</b>\n\n"
    "💳 شماره کارت: <code>{card}</code>\n"
    "👤 صاحب کارت: {holder}\n"
    "⬇️ حداقل خرید: {min_gb} گیگ\n"
    "⬆️ حداکثر خرید: {max_gb} گیگ\n"
    "💰 قیمت هر گیگ: {price} تومان\n\n"
    "برای تغییر، یکی را بزنید. تا کارت و قیمت تنظیم نشود، ادمین‌ها نمی‌توانند شارژ کنند."
)
RB_SETTING_DEFAULT = "{value} (پیش‌فرض)"
RB_SETTING_PROMPTS = {
    "card_number": "💳 شماره کارت (۱۲ تا ۱۹ رقم) را بفرستید. برای پاک‌کردن «-» بفرستید:",
    "card_holder": "👤 نام صاحب کارت را بفرستید. برای پاک‌کردن «-» بفرستید:",
    "min_gb": "⬇️ حداقل گیگ هر خرید را بفرستید. «-» یعنی پیش‌فرض:",
    "max_gb": "⬆️ حداکثر گیگ هر خرید را بفرستید. «-» یعنی پیش‌فرض:",
    "price_per_gb": "💰 قیمت هر گیگ را به تومان بفرستید:",
}
RB_SETTING_NUMBER_INVALID = "⚠️ یک عدد معتبر بفرستید."
RB_SETTING_SAVED = "✅ ذخیره شد."

# Owner: the occasion
RB_OCCASION_TEXT = (
    "🎉 <b>مناسبت‌های تخفیفی</b>\n"
    "آیا می‌خواهید مناسبت‌های تخفیفی روی پنل شما هم اعمال شود؟\n"
    "تم‌ها و تخفیف‌های مناسبتی مثل کریسمس، شب یلدا یا بلک فرایدی، اگر در پنل اصلی MIT VPN فعال باشند، "
    "برای پنل و ربات شما هم اعمال می‌شوند.\n\n"
    "وضعیت: {state}"
)
RB_OCCASION_STATE_ON = "✅ روشن"
RB_OCCASION_STATE_OFF = "⏹ خاموش"

# Owner: members' bot requests
RB_NO_BOT_REQUESTS = "✅ درخواست رباتی در انتظار نیست."
RB_BOT_REQUESTS_HEADER = "🤖 درخواست‌های ربات در انتظار: {count}"
RB_BOTREQ_APPROVED = "✅ تأیید شد و برای پشتیبانی فرستاده شد"
RB_BOTREQ_REJECTED_TOAST = "❌ رد شد"
RB_BOTREQ_GONE = "⚠️ این درخواست دیگر باز نیست."

# Guest: a stranger buying a new panel (the reseller's bot sells like the main one)
RB_WELCOME_GUEST = (
    "سلام {name} 👋\n"
    "به ربات <b>{brand}</b> خوش آمدید.\n"
    "برای خرید پنل جدید «🛒 خرید پنل جدید» را بزنید."
)
RB_BUY_NOT_READY = "⚠️ خرید از این ربات هنوز راه‌اندازی نشده است. با مدیر {brand} در ارتباط باشید."
RB_BUY_ASK_GB = (
    "🛒 <b>خرید پنل جدید</b>\n\n"
    "چند گیگابایت می‌خواهید؟ (از {min_gb:g} تا {max_gb:g} گیگ)\n"
    "قیمت هر گیگابایت: {price} تومان"
)
RB_BUY_CARD_INSTRUCTIONS = (
    "🛒 <b>خرید پنل جدید</b>\n"
    "👤 نام کاربری: <code>{username}</code>\n"
    "📊 حجم: {gb:g} گیگابایت\n\n"
    "💳 لطفاً مبلغ <b>{price:,}</b> تومان را به شماره کارت زیر واریز کنید:\n\n"
    "<code>{card_number}</code>\n"
    "{holder_line}"
    "{discount_line}"
)
RB_OCCASION_LINE = "🎉 تخفیف مناسبتی: {percent}٪\n"
RB_BUY_SUBMITTED = (
    "⏳ رسید شما ثبت شد و برای بررسی به مدیر {brand} فرستاده شد. "
    "پس از تأیید، اطلاعات ورود همین‌جا برای شما ارسال می‌شود."
)
RB_BUY_TOO_MANY = "⚠️ شما {limit} خرید در انتظار بررسی دارید. تا بررسی آن‌ها خرید تازه ثبت نکنید."
RB_BUY_GONE = "⚠️ این خرید دیگر معتبر نیست. دوباره از «🛒 خرید پنل جدید» شروع کنید."
RB_BUY_STRAY_PHOTO = (
    "🖼 تصویر دریافت شد، اما خرید بازی ندارید.\n"
    "اگر این رسید پرداخت است، اول «🛒 خرید پنل جدید» را بزنید و پس از نمایش شماره کارت، رسید را بفرستید."
)

# Owner: the purchases waiting for them
RB_NO_SALES = "✅ خریدی در انتظار بررسی نیست."
RB_SALES_HEADER = "🛍 خریدهای در انتظار: {shown} از {total}"
RB_SALE_CAPTION = (
    "🛒 <b>خرید پنل جدید #{id}</b>\n"
    "👤 خریدار: {buyer}\n"
    "🆔 آیدی عددی: <code>{telegram_id}</code>\n"
    "▪️ نام کاربری پنل: <code>{username}</code>\n"
    "📊 حجم: {gb:g} گیگابایت\n"
    "💰 مبلغ: {amount:,} تومان{code_line}{occasion_line}"
)
RB_SALE_OCCASION_LINE = "\n🎉 تخفیف مناسبتی: {percent}٪"
RB_SALE_GONE = "⚠️ این خرید پیدا نشد."
RB_SALE_ALREADY = "ℹ️ این خرید قبلاً بررسی شده است."
RB_SALE_APPROVED_OWNER = (
    "✅ خرید #{id} تأیید شد: پنل <b>{username}</b> با {gb:g} گیگابایت ساخته شد "
    "و در صورت‌حساب هفتگی شما ثبت می‌شود."
)
RB_SALE_FAILED_OWNER = (
    "⚠️ خرید #{id} انجام نشد و هیچ حجمی داده نشد.\n"
    "علت: {error}\n"
    "به خریدار گفته شد که خرید در حال بررسی است. اگر پرداخت کرده، با او هماهنگ کنید."
)
RB_SALE_NOT_SENT_OWNER = "\n\n⚠️ پیام به خریدار نرسید؛ اطلاعات ورود در پیام بعدی است، خودتان برایش بفرستید."
# The login block the reseller gets after an approval (the buyer's own copy is
# RB_SALE_APPROVED_BUYER). The main bot's superadmin copy is PANEL_LINK_INFO.
RB_SALE_CREDENTIALS_OWNER = (
    "🔐 اطلاعات ورود پنل خریدار\n"
    "👤 خریدار: {buyer}\n"
    "🆔 آیدی عددی: <code>{telegram_id}</code>\n"
    "🗄 سرور: {panel}\n\n"
    "👤 نام کاربری: <code>{username}</code>\n"
    "🔑 رمز عبور: <code>{password}</code>\n"
    "📊 حجم: {gb:g} گیگابایت"
)
RB_SALE_ERRORS = {
    "no_panel": "هیچ سروری به حساب شما اختصاص داده نشده است",
    "taken": "این نام کاربری دیگر آزاد نیست",
    "internal": "خطای پیش‌بینی‌نشده؛ گزارش را به پشتیبانی بدهید",
}
# The login a buyer (or a member made in the web panel) is handed. No links in
# the text: the reseller's login addresses are the inline buttons under it.
RB_SALE_APPROVED_BUYER = (
    "🎉 پنل شما آماده است!\n\n"
    "👤 نام کاربری: <code>{username}</code>\n"
    "🔑 رمز عبور: <code>{password}</code>\n"
    "📊 حجم: {gb:g} گیگابایت\n\n"
    "برای مدیریت پنل خود از منوی زیر استفاده کنید."
)
# The second message, which only exists to put the member menu on their keyboard.
RB_MEMBER_MENU_PROMPT = "منوی پنل شما 👇"
RB_SALE_FAILED_BUYER = (
    "⏳ خرید #{id} شما در حال بررسی است و هنوز تکمیل نشده است. "
    "لطفاً با پشتیبانی {brand} تماس بگیرید.{contact}"
)
RB_SALE_CONTACT = "\n👉 {contact}"
RB_SALE_ASK_REASON = (
    "❌ خرید #{id} رد می‌شود. اگر می‌خواهید دلیل را برای خریدار بنویسید همین‌جا بفرستید، "
    "وگرنه «بدون دلیل» را بزنید."
)
RB_SALE_REJECTED_BUYER = "❌ خرید #{id} شما توسط {brand} رد شد.{reason} اگر پرداخت کرده‌اید، با پشتیبانی تماس بگیرید."
RB_SALE_REASON_LINE = "\nدلیل: {reason}"
RB_SALE_REJECTED_OWNER = "❌ خرید #{id} رد شد و به خریدار اطلاع داده شد."

# Sent to the reseller, in their own bot, the first time a Telegram account starts it
# (the main bot's NEW_START_NOTIFICATION_*; every value is HTML-escaped by the sender).
RB_NEW_START_NOTICE = (
    "👤 کاربر جدیدی ربات شما را استارت کرد\n"
    "نام: {full_name}\n"
    "یوزرنیم: {username}\n"
    "آیدی عددی: <code>{telegram_id}</code>\n"
    "وضعیت: {status}"
)
RB_NEW_START_LINKED = "متصل ✅ (پنل‌ها: {panels})"
RB_NEW_START_UNLINKED = "متصل نشده ⚠️"
BTN_RB_MESSAGE_USER = "💬 پیام به کاربر"

# Sent through the MAIN bot to a reseller whose bot token Telegram refused.
RB_TOKEN_REFUSED = (
    "⚠️ تلگرام توکن ربات شما (@{bot}) را نپذیرفت؛ ربات خاموش شد.\n"
    "اگر توکن را در BotFather عوض کرده‌اید، توکن تازه را به پشتیبانی بدهید تا دوباره روشن شود."
)
# Recovery backup size milestone alerts sent to the configured Telegram chat.
RECOVERY_BACKUP_SIZE_MILESTONE = "نسخه پشتیبان MIT Panel به حجم {size_mb} مگابایت رسید."
