type Unit = 'count' | 'gb' | 'money' | 'price' | 'percent' | 'day' | 'rate'
type MetricInfo = { label: string; unit: Unit; adverse?: boolean }

export const metrics = {
    created: { label: 'کانفیگ جدید', unit: 'count' },
    unique_created: { label: 'حساب‌های ایجادشدهٔ یکتا', unit: 'count' },
    resets: { label: 'بازنشانی مصرف در MIT', unit: 'count' },
    unique_reset: { label: 'کاربران یکتای بازنشانی‌شده', unit: 'count' },
    renewed: { label: 'تمدید انقضای مشاهده‌شده', unit: 'count' },
    quota_extended: { label: 'افزایش سقف مصرف مشاهده‌شده', unit: 'count' },
    deleted: { label: 'حذف تأییدشده در MIT', unit: 'count', adverse: true },
    disabled: { label: 'غیرفعال‌شدن مشاهده‌شده', unit: 'count', adverse: true },
    reactivated: { label: 'فعال‌شدن دوبارهٔ کاربر', unit: 'count' },
    expired: { label: 'انقضای مشاهده‌شده', unit: 'count', adverse: true },
    transferred_in: { label: 'انتقال ورودی مشاهده‌شده', unit: 'count' },
    transferred_out: { label: 'انتقال خروجی مشاهده‌شده', unit: 'count', adverse: true },
    active: { label: 'کاربران فعال در پایان بازه', unit: 'count' },
    consumers: { label: 'کاربران دارای مصرف ثبت‌شده', unit: 'count' },
    users_start: { label: 'کل کاربران در ابتدای بازه', unit: 'count' },
    users_end: { label: 'کل کاربران در پایان بازه', unit: 'count' },
    net_users: { label: 'رشد خالص کاربران', unit: 'count' },
    created_per_day: { label: 'میانگین روزانهٔ ساخت کانفیگ', unit: 'rate' },
    resets_per_day: { label: 'میانگین روزانهٔ بازنشانی', unit: 'rate' },
    consumption_gb: { label: 'مصرف ثبت‌شده', unit: 'gb' },
    balance_start: { label: 'ماندهٔ ترافیک ابتدای بازه', unit: 'gb' },
    balance_end: { label: 'ماندهٔ ترافیک پایان بازه', unit: 'gb' },
    consumption_per_day: { label: 'میانگین روزانهٔ مصرف', unit: 'gb' },
    consumption_per_active: { label: 'مصرف به‌ازای کاربر فعال در پایان بازه', unit: 'gb' },
    purchase_to_consumption: { label: 'نسبت خرید به مصرف', unit: 'rate' },
    balance_days: { label: 'روزهای تقریبی تا اتمام اعتبار', unit: 'day' },
    receivables: { label: 'مطالبات منتسب در پایان بازه', unit: 'money', adverse: true },
    gross_sales: { label: 'درآمد فروش پیش از تعدیل', unit: 'money' },
    revenue: { label: 'درآمد خالص فروش', unit: 'money' },
    cash_received: { label: 'وجه نقد دریافتی کل', unit: 'money' },
    cash_received_recorded: { label: 'وجه نقد مستند', unit: 'money' },
    credit: { label: 'خرید اعتباری هفتگی', unit: 'money', adverse: true },
    settlements: { label: 'وصول تسویه‌های هفتگی', unit: 'money' },
    discounts: { label: 'تخفیف و بخشودگی', unit: 'money', adverse: true },
    realized_price: { label: 'قیمت تحقق‌یافتهٔ هر گیگ ثبت‌شده', unit: 'price' },
    cost: { label: 'هزینهٔ ترافیک', unit: 'money', adverse: true },
    profit: { label: 'سود ناخالص MIT', unit: 'money' },
    margin: { label: 'حاشیهٔ سود ناخالص', unit: 'percent' },
    revenue_share: { label: 'سهم از درآمد کل', unit: 'percent' },
    profit_share: { label: 'سهم از سود ناخالص کل', unit: 'percent' },
    purchases: { label: 'دفعات خرید موفق ترافیک', unit: 'count' },
    average_purchase: { label: 'میانگین مبلغ خرید', unit: 'money' },
    purchased_gb: { label: 'ترافیک خریداری‌شده', unit: 'gb' },
    gifted_gb: { label: 'ترافیک رایگان خالص', unit: 'gb' },
    supplied_gb: { label: 'مجموع خرید و هدیه', unit: 'gb' },
    days_since_purchase: { label: 'روزهای سپری‌شده از آخرین خرید', unit: 'day', adverse: true },
} satisfies Record<string, MetricInfo>

export type Metric = keyof typeof metrics
export const metricKeys = Object.keys(metrics) as Metric[]
export const metricInfo: Record<Metric, MetricInfo> = metrics

export const healthLabels = {
    strong_growth: 'رشد قوی', growing: 'در حال رشد', stable: 'پایدار', declining: 'در حال افت',
    significant_decline: 'افت قابل توجه', high_churn_risk: 'ریسک بالای ریزش',
    potentially_inactive: 'احتمال توقف فعالیت', newly_active: 'تازه فعال', reactivated: 'فعالیت ازسرگرفته',
    insufficient: 'داده ناکافی',
}
export type Health = keyof typeof healthLabels

export const severityLabels = {
    stable: 'پایدار', increase: 'افزایش قابل توجه', decrease: 'کاهش قابل توجه',
    strong_increase: 'افزایش شدید', strong_decrease: 'کاهش شدید', severe_decrease: 'کاهش بحرانی',
    new_activity: 'فعالیت جدید', inactive: 'بدون فعالیت', missing: 'داده ناکافی',
    absolute_only: 'فقط اختلاف مطلق',
}
type Severity = keyof typeof severityLabels
export interface Change { absolute: number | null; percent: number | null; severity: Severity }

export const signalLabels: Record<string, string> = {
    existing_balance: 'خرید کم شده، در حالی که مصرف و تعداد کاربران افت محسوسی ندارند و اعتبار کافی باقی مانده است. احتمالاً مشتری از ماندهٔ قبلی استفاده می‌کند.',
    buying_opportunity: 'مصرف بالا رفته و ماندهٔ اعتبار کاهش یافته یا برای کمتر از دو هفته کافی است. زمان خرید بعدی را با مشتری بررسی کنید.',
    profitability: 'سود ناخالص کاهش یافته و درآمد افت هم‌سطحی ندارد یا حجم خرید رشد کرده است. قیمت تحقق‌یافته، تخفیف و هزینه را بررسی کنید.',
    slower_acquisition: 'ایجاد کانفیگ کاهش و بازنشانی بیشتر شده است. مصرف و تعداد کاربران فعال افت محسوسی ندارند؛ جذب مشتری تازه را بررسی کنید.',
    collection_risk: 'مصرف، خرید اعتباری و مطالبات بالا رفته‌اند و تسویه کاهش یافته است. وضعیت وصول و سقف اعتبار را بررسی کنید.',
    consumption_leading: 'مصرف زودتر از خرید افت کرده است. علت کاهش استفاده را پیگیری کنید.',
    creation_leading: 'ایجاد کانفیگ کاهش یافته و مصرف هنوز افت محسوسی ندارد. جذب کاربران جدید را پیگیری کنید.',
    sudden_drop: 'حداقل دو شاخص عملیاتی به‌شدت افت کرده‌اند. تغییرات حساب یا فعالیت مشتری را بررسی کنید.',
    observed_inactivity: 'در بازهٔ انتخابی ساخت، بازنشانی، خرید و مصرف ثبت نشده‌اند. فعالیت این مشتری در دست‌کم دو ماه کامل پیشین ثبت شده است.',
    resumed_activity: 'فعالیت در بازهٔ انتخابی ثبت شده است. ماه کامل قبل بدون فعالیت بود و سابقهٔ فعال قدیمی‌تری وجود دارد.',
    first_observed_activity: 'فعالیت در بازهٔ انتخابی ثبت شده است و دوره‌های کامل قبلی در سابقهٔ قابل مقایسه بدون فعالیت بودند.',
}

export const actions: Record<Health, string> = {
    strong_growth: 'روند رشد و نیاز بعدی به اعتبار را با مشتری بررسی کنید.',
    growing: 'روند فعالیت مشتری را در ماه بعد پیگیری کنید.',
    stable: 'روند را در مقایسهٔ بعدی بررسی کنید.',
    declining: 'علت کاهش فعالیت را از مشتری پیگیری کنید.',
    significant_decline: 'با مشتری تماس بگیرید و علت افت شاخص‌های عملیاتی را بررسی کنید.',
    high_churn_risk: 'تماس با مشتری و بررسی علت افت فعالیت را در اولویت قرار دهید.',
    potentially_inactive: 'از مشتری دربارهٔ ادامهٔ همکاری و وضعیت سرویس سؤال کنید.',
    newly_active: 'شروع فعالیت و نیازهای نخست مشتری را پیگیری کنید.',
    reactivated: 'بازگشت فعالیت و نیازهای فعلی مشتری را پیگیری کنید.',
    insufficient: 'برای ارزیابی، پوشش شاخص‌های عملیاتی در بازه‌های بعدی را بررسی کنید.',
}

export interface Period {
    key: string
    label: string
    start: string
    end_exclusive: string
    days: number
    partial: boolean
}

export type Values = Record<Metric, number | null>
type Coverage = {
    ledger_complete: boolean
    coverage?: number
    counter_gaps?: number
    polling_gaps?: number
    observed_gb?: number | null
    observed_events?: Partial<Record<Metric, number>>
    legacy_balance_gb?: number | null
    first_at?: number | null
    last_activity?: number | null
}

export interface Customer {
    id: string
    username: string
    archived: boolean
    unresolved: boolean
    current: Values
    comparison: Values
    changes: Record<Metric, Change>
    coverage: { current: Coverage; comparison: Coverage }
    health: {
        category: Health
        priority: number
        confidence: 'high' | 'medium' | 'low'
        operational_pairs: number
        evidence: Metric[]
        signals: string[]
        streak: { growing: number; declining: number }
    }
    last_activity: number | null
    last_purchase: number | null
    purchases: { at: number; amount: number; gb: number; method: string }[]
    events: { at: number; kind: string; source: 'mit' | 'observed' }[]
    averages: { revenue: number | null; profit: number | null }
    trend: { key: string; values: Partial<Values> }[]
}

export interface CustomerReport {
    selected: Period
    comparison: Period
    matched_days: boolean
    threshold: number
    months: Period[]
    coverage: { ledger_since: number | null; inventory_since: number | null; last_read: number | null }
    summary: {
        total: number
        classes: Partial<Record<Health, number>>
        growth_revenue: number | null
        decline_revenue: number | null
        revenue_change: number | null
        profit_change: number | null
    }
    customers: Customer[]
}

export const sortLabels = {
    revenue_loss: 'بیشترین کاهش درآمد',
    profit_loss: 'بیشترین کاهش سود',
    percent_decline: 'بیشترین درصد کاهش',
    consumption_loss: 'بیشترین کاهش مصرف',
    risk: 'بالاترین ریسک ریزش',
    revenue_growth: 'بیشترین افزایش درآمد',
    profit_growth: 'بیشترین افزایش سود',
    creation_growth: 'بیشترین افزایش ساخت کانفیگ',
    name: 'نام مشتری',
}
export type Sort = keyof typeof sortLabels
export const filterLabels = {
    significant: 'تغییر قابل توجه', all: 'همه مشتریان', increase: 'همه افزایش‌ها',
    decrease: 'همه کاهش‌ها', strong_increase: 'افزایش شدید', strong_decrease: 'کاهش شدید یا بحرانی',
    severe_decrease: 'کاهش بحرانی', new_activity: 'فعالیت جدید', missing: 'داده ناکافی',
}
export type Filter = keyof typeof filterLabels

function matches(change: Change, filter: Filter): boolean {
    const { severity } = change
    switch (filter) {
        case 'significant': return severity.includes('increase') || severity.includes('decrease')
        case 'increase': return severity.includes('increase')
        case 'decrease': return severity.includes('decrease')
        case 'strong_decrease': return severity === 'strong_decrease' || severity === 'severe_decrease'
        case 'all': return true
        default: return severity === filter
    }
}

export function filterCustomers(customers: Customer[], search: string, filter: Filter, metric: Metric | 'all', health: Health | 'all', sort: Sort) {
    const query = search.trim().toLocaleLowerCase()
    const keys = metric === 'all' ? metricKeys : [metric]
    const score = (row: Customer): number => {
        switch (sort) {
            case 'risk': return -row.health.priority
            case 'revenue_growth': return -(row.changes.revenue.absolute ?? -Infinity)
            case 'profit_growth': return -(row.changes.profit.absolute ?? -Infinity)
            case 'creation_growth': return -(row.changes.created.percent ?? -Infinity)
            case 'profit_loss': return row.changes.profit.absolute ?? Infinity
            case 'consumption_loss': return row.changes.consumption_gb.absolute ?? Infinity
            case 'percent_decline': return Math.min(...keys.map((key) => row.changes[key].percent ?? Infinity))
            case 'name': return 0
            case 'revenue_loss': return row.changes.revenue.absolute ?? Infinity
        }
    }
    return customers.filter((row) =>
        row.username.toLocaleLowerCase().includes(query)
        && (health === 'all' || health === row.health.category)
        && keys.some((key) => matches(row.changes[key], filter)),
    ).sort((a, b) => score(a) - score(b)
        || (sort === 'risk' ? (a.changes.revenue.absolute ?? Infinity) - (b.changes.revenue.absolute ?? Infinity) : 0)
        || a.username.localeCompare(b.username, 'fa'))
}

const csvCell = (value: string | number | null) => {
    const text = value === null ? '' : String(value)
    const sanitized = typeof value === 'string' && /^[\s]*[=+@-]|^[\t\r\n]/.test(value) ? "'" + text : text
    return '"' + sanitized.replace(/"/g, '""') + '"'
}

export function reportCsv(report: CustomerReport, filtered: Customer[]) {
    const columns = ['مشتری', 'وضعیت', 'اطمینان', 'ماه انتخابی', 'ماه مقایسه', 'روزهای بازه انتخابی', 'روزهای بازه مقایسه',
        'پوشش عملیات ماه انتخابی', 'پوشش عملیات ماه مقایسه', 'پوشش مالی ماه انتخابی', 'پوشش مالی ماه مقایسه',
        'آخرین خرید (UTC)', 'آخرین فعالیت (UTC)', 'پیگیری پیشنهادی', 'دامنهٔ داده‌های عملیاتی',
        'وجه نقد مستند', 'مانده تاریخی بازه انتخابی (گیگ، زمان نامشخص)', 'مانده تاریخی بازه مقایسه (گیگ، زمان نامشخص)',
        ...metricKeys.flatMap((key) => ['انتخابی', 'مقایسه', 'اختلاف', 'درصد تغییر', 'طبقه‌بندی'].map((suffix) => metricInfo[key].label + ' / ' + suffix))]
    const timestamp = (epoch: number | null) => epoch ? new Date(epoch * 1000).toISOString() : null
    const rows = filtered.map((row) => [row.username, healthLabels[row.health.category], row.health.confidence,
        report.selected.key, report.comparison.key, report.selected.days, report.comparison.days,
        row.coverage.current.coverage ?? null, row.coverage.comparison.coverage ?? null,
        row.coverage.current.ledger_complete ? 'کامل' : 'ناقص', row.coverage.comparison.ledger_complete ? 'کامل' : 'ناقص',
        timestamp(row.last_purchase), timestamp(row.last_activity), actions[row.health.category],
        'بازنشانی و حذف تأییدشدهٔ MIT؛ رویدادهای مرزبان مشاهده‌ای؛ مصرف به زمان نمونه نسبت داده می‌شود',
        'فقط دریافت‌های دارای سند؛ تاریخچه ناقص است',
        row.coverage.current.legacy_balance_gb ?? null, row.coverage.comparison.legacy_balance_gb ?? null,
        ...metricKeys.flatMap((key) => [row.current[key], row.comparison[key], row.changes[key].absolute,
            row.changes[key].percent, severityLabels[row.changes[key].severity]])])
    return '\uFEFF' + [columns, ...rows].map((row) => row.map(csvCell).join(',')).join('\r\n')
}
