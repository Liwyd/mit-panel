// Turn any API/axios error into a human-readable Persian "خطای <code> — <reason>"
// string, translating the server's message so the user sees the real cause.

const HTTP_REASONS: Record<number, string> = {
    400: 'درخواست نامعتبر',
    401: 'نشست منقضی شده؛ دوباره وارد شوید',
    403: 'دسترسی مجاز نیست (رد دسترسی یا رسیدن به سقف)',
    404: 'یافت نشد',
    405: 'متد مجاز نیست',
    408: 'زمان درخواست تمام شد',
    409: 'تداخل (از قبل وجود دارد)',
    413: 'حجم درخواست بیش از حد است',
    422: 'داده‌ی نامعتبر',
    429: 'درخواست بیش از حد',
    500: 'خطای سرور',
    501: 'پیاده‌سازی نشده',
    502: 'پاسخ نامعتبر از سرور مقصد (پنل در دسترس نیست)',
    503: 'سرویس در دسترس نیست (پنل مقصد خاموش است)',
    504: 'مهلت پاسخ سرور مقصد تمام شد',
}

/** Shown on the login page to a reseller's member who signed in on the panel's own address. */
export const RESELLER_LINK_MESSAGE = 'لطفاً از لینک پنل نماینده‌ی خود وارد شوید'

// Exact English message -> Persian
const EXACT: Record<string, string> = {
    reseller_link: RESELLER_LINK_MESSAGE,
    'Admin with this username already exists': 'ادمینی با این نام کاربری از قبل وجود دارد',
    'Admin not found': 'ادمین پیدا نشد',
    'Panel with this name already exists': 'پنلی با این نام از قبل وجود دارد',
    'Failed to connect to the panel with provided credentials': 'اتصال به پنل با اطلاعات واردشده ناموفق بود',
    'Panel not found': 'پنل پیدا نشد',
    'Only Marzban panels support inbound selection': 'فقط پنل‌های مرزبان از انتخاب inbound پشتیبانی می‌کنند',
    'Database file not found': 'فایل دیتابیس پیدا نشد',
    'Only .db files are allowed': 'فقط فایل‌های .db مجاز هستند',
    'News not found': 'خبر پیدا نشد',
    'Only image files are allowed': 'فقط فایل‌های تصویری مجاز هستند',
    'No logo set': 'لوگویی تنظیم نشده است',
    'Not authorized to access this resource.': 'اجازه‌ی دسترسی به این بخش را ندارید',
    'Could not validate credentials': 'اعتبارسنجی ناموفق بود؛ دوباره وارد شوید',
    'Access denied. Only superadmin can access this endpoint': 'دسترسی رد شد؛ فقط سوپرادمین به این بخش دسترسی دارد',
    'Incorrect username or password': 'نام کاربری یا رمز عبور اشتباه است',
    'No users found': 'کاربری یافت نشد',
    'Your admin account is inactive. Contact support.': 'حساب ادمین شما غیرفعال است. با پشتیبانی تماس بگیرید.',
    'Your panel is suspended because an invoice is overdue. Pay it in the bot to restore access.':
        'پنل شما به علت معوق ماندن فاکتور مسدود شده است. برای بازگشت دسترسی، فاکتور را از طریق ربات پرداخت کنید.',
    'Your panel is suspended because your weekly balance is unpaid. Top up in the bot to restore access.':
        'پنل شما به علت پرداخت نشدن موجودی هفتگی مسدود شده است. برای بازگشت دسترسی، از طریق ربات حسابتان را شارژ کنید.',
    'Your panel has been suspended. Contact support.': 'پنل شما مسدود شده است. با پشتیبانی تماس بگیرید.',
    'This email is reserved by another admins': 'این ایمیل قبلاً توسط ادمین دیگری گرفته شده است',
    'This username already exists on the panel': 'این نام کاربری از قبل روی پنل وجود دارد',
    'Failed to create the user on the panel. Check the username and panel connection.':
        'ساخت کاربر روی پنل ناموفق بود. نام کاربری و اتصال پنل را بررسی کنید.',
    'User not found': 'کاربر پیدا نشد',
    'Failed to update user': 'به‌روزرسانی کاربر ناموفق بود',
    'Failed to reset user usage': 'ریست مصرف کاربر ناموفق بود',
    'Database restored successfully. Please restart the container to apply changes.':
        'دیتابیس با موفقیت بازیابی شد. برای اعمال تغییرات، کانتینر را ری‌استارت کنید.',
    // Reseller («نماینده») tier
    'Reseller access required': 'این بخش فقط برای نماینده‌هاست',
    'No such reseller': 'نماینده پیدا نشد',
    'No such member': 'چنین ادمینی در میان ادمین‌های شما نیست',
    'No such admin': 'ادمین پیدا نشد',
    'No such code': 'چنین کدی وجود ندارد',
    'That username is already taken': 'این نام کاربری قبلاً گرفته شده است',
    'An admin with that username already exists': 'ادمینی با این نام کاربری از قبل وجود دارد',
    'Username may only use English letters, digits, _ . - (3-50 characters)':
        'نام کاربری فقط می‌تواند حروف انگلیسی، عدد و _ . - باشد (۳ تا ۵۰ نویسه)',
    'Password must be 8-100 characters with a letter and a digit':
        'رمز باید ۸ تا ۱۰۰ نویسه و شامل حداقل یک حرف انگلیسی و یک عدد باشد',
    'That panel is not assigned to you': 'این پنل به شما اختصاص داده نشده است',
    'Member limit reached': 'به سقف تعداد ادمین‌ها رسیده‌اید',
    'This member is already locked': 'این ادمین از قبل قفل است',
    'The member could not be locked': 'قفل کردن ادمین انجام نشد',
    'This member is not locked': 'این ادمین قفل نیست',
    'This lock was not set by you': 'این قفل مالی است و شما آن را نگذاشته‌اید',
    'The member could not be unlocked; try again': 'باز کردن قفل انجام نشد؛ دوباره تلاش کنید',
    'Unlock this member before changing their password': 'پیش از تغییر رمز، قفل این ادمین را باز کنید',
    "This member's panel is not a Marzban panel": 'پنل این ادمین از نوع مرزبان نیست',
    "This is the panel's own service account": 'این حساب سرویس خود پنل است',
    'That code already exists': 'این کد از قبل وجود دارد',
    'Code limit reached': 'به سقف تعداد کدها رسیده‌اید',
    'card_number must be 12-19 digits': 'شماره کارت باید ۱۲ تا ۱۹ رقم باشد',
    'min_gb cannot be above max_gb': 'حداقل حجم نمی‌تواند از حداکثر بیشتر باشد',
    'bf_ends_at is required while the occasion is on': 'برای روشن بودن مناسبت، تاریخ پایان لازم است',
    'The file is empty': 'فایل خالی است',
    'The file is larger than 512 KB': 'حجم فایل بیش از ۵۱۲ کیلوبایت است',
    'Animated images are not supported': 'تصویر متحرک پشتیبانی نمی‌شود',
    'This admin already belongs to a reseller': 'این ادمین از قبل زیرمجموعه‌ی یک نماینده است',
    'This admin is a member of a reseller; detach them first': 'این ادمین زیرمجموعه‌ی یک نماینده است؛ ابتدا او را جدا کنید',
    'This admin is already a reseller': 'این ادمین خودش نماینده است',
    'A reseller cannot be attached to another reseller': 'نماینده را نمی‌شود زیرمجموعه‌ی نماینده‌ی دیگر کرد',
    'A reseller cannot be their own member': 'نماینده نمی‌تواند زیرمجموعه‌ی خودش باشد',
}

// Dynamic messages (regex). Use $1 for the captured part.
const PATTERNS: Array<[RegExp, string]> = [
    [/^Insufficient traffic to add this user, your limit: (.+)$/, 'حجم کافی برای ساخت این کاربر ندارید؛ سقف شما: $1'],
    [/^Insufficient traffic to update this user, your limit: (.+)$/, 'حجم کافی برای ویرایش این کاربر ندارید؛ سقف شما: $1'],
    [/^Insufficient traffic to reset usage for this user, your limit: (.+)$/, 'حجم کافی برای ریست این کاربر ندارید؛ سقف شما: $1'],
    [/^Failed to fetch inbounds: (.+)$/, 'دریافت inboundها ناموفق بود: $1'],
    [/^Failed to restore database: (.+)$/, 'بازیابی دیتابیس ناموفق بود: $1'],
    [/^Failed to retrieve logs: (.+)$/, 'دریافت لاگ‌ها ناموفق بود: $1'],
    [/^Failed to retrieve news: (.+)$/, 'دریافت اخبار ناموفق بود: $1'],
    [/^Failed to add news: (.+)$/, 'افزودن خبر ناموفق بود: $1'],
    [/^Failed to delete news: (.+)$/, 'حذف خبر ناموفق بود: $1'],
    [/^The (?:PNG|JPEG|WebP) file is .+$/, 'فایل تصویر معتبر نیست'],
    [/^The image must be at most (\d+)x\d+ pixels$/, 'ابعاد تصویر باید حداکثر $1 در $1 پیکسل باشد'],
    [/^Marzban rejected the password change \(status (\d+)\)$/, 'مرزبان تغییر رمز را نپذیرفت (کد $1)'],
    [/^Could not reach Marzban: (.+)$/, 'اتصال به مرزبان برقرار نشد: $1'],
    [/^This admin is on (.+) billing; turn it off first$/, 'این ادمین روی صورتحساب «$1» است؛ ابتدا آن را خاموش کنید'],
    [/^Not an active Marzban panel: (.+)$/, 'پنل مرزبانِ فعال نیست: $1'],
]

function translate(msg: string): string {
    if (!msg) return msg
    const trimmed = msg.trim()
    if (EXACT[trimmed]) return EXACT[trimmed]
    for (const [re, fa] of PATTERNS) {
        const m = trimmed.match(re)
        if (m) return fa.replace('$1', m[1] ?? '')
    }
    return msg
}

export function formatApiError(error: any): string {
    // No response at all (offline / DNS / CORS / timeout)
    if (error?.code === 'ERR_NETWORK' || (error?.request && !error?.response)) {
        return 'خطای شبکه — اتصال به سرور برقرار نشد'
    }

    const status: number | undefined = error?.response?.status
    const data = error?.response?.data

    let serverMsg = ''
    if (data && typeof data === 'object') {
        if (typeof data.message === 'string') {
            serverMsg = data.message
        } else if (typeof data.detail === 'string') {
            serverMsg = data.detail
        } else if (Array.isArray(data.detail)) {
            serverMsg = data.detail
                .map((d: any) => d?.msg || '')
                .filter(Boolean)
                .join('; ')
        }
    } else if (typeof data === 'string' && data) {
        // A gateway error (nginx 502/504) answers with a whole HTML page.
        // Dumping that into an alert is unreadable, so fall back to the plain
        // reason for the status code instead.
        const looksLikeHtml = /^\s*(<!doctype|<html|<head|<body)/i.test(data)
        serverMsg = looksLikeHtml ? '' : data
    }

    const translated = translate(serverMsg)
    const reason = status ? HTTP_REASONS[status] || 'خطا' : ''

    if (status && translated) return `خطای ${status} — ${translated}`
    if (status) return `خطای ${status} — ${reason}`
    if (translated) return translated
    return error?.message || 'خطای ناشناخته'
}
