import type { MonNotifyLevel, MonRange, MonServerStatus, MonSeverity } from '@/types'

export const RANGES: { key: MonRange; label: string }[] = [
    { key: 'live', label: 'زنده' },
    { key: '1h', label: '۱ ساعت' },
    { key: '6h', label: '۶ ساعت' },
    { key: '24h', label: '۲۴ ساعت' },
    { key: '7d', label: '۷ روز' },
    { key: '30d', label: '۳۰ روز' },
    { key: '90d', label: '۹۰ روز' },
]

export function isRange(value: string | null): value is MonRange {
    return RANGES.some((r) => r.key === value)
}

export const RANGE_SECONDS: Record<Exclude<MonRange, 'live'>, number> = {
    '1h': 3600,
    '6h': 6 * 3600,
    '24h': 86400,
    '7d': 7 * 86400,
    '30d': 30 * 86400,
    '90d': 90 * 86400,
}

/** Polling cadence: the fleet every 10 s live, otherwise once a minute. */
export const LIVE_POLL_MS = 10_000
export const SLOW_POLL_MS = 60_000

export interface StatusMeta {
    label: string
    /** Text colour for the label. */
    text: string
}

export const STATUS_META: Record<MonServerStatus, StatusMeta> = {
    online: { label: 'آنلاین', text: 'text-emerald-600 dark:text-emerald-400' },
    stale: { label: 'داده‌ی قدیمی', text: 'text-amber-600 dark:text-amber-400' },
    offline: { label: 'آفلاین', text: 'text-destructive' },
    connecting: { label: 'در حال اتصال', text: 'text-muted-foreground' },
}

export const SEVERITY_RANK: Record<MonSeverity, number> = { info: 1, warning: 2, critical: 3 }

export const SEVERITY_META: Record<MonSeverity, { label: string; badge: string; text: string; color: string }> = {
    critical: {
        label: 'بحرانی',
        badge: 'border-transparent bg-destructive text-destructive-foreground',
        text: 'text-destructive',
        color: '#dc2626',
    },
    warning: {
        label: 'هشدار',
        badge: 'border-transparent bg-amber-500/20 text-amber-700 dark:text-amber-300',
        text: 'text-amber-600 dark:text-amber-400',
        color: '#d97706',
    },
    info: {
        label: 'اطلاع',
        badge: 'border-transparent bg-[color-mix(in_srgb,var(--pf-s1)_16%,transparent)] text-[color:var(--pf-s1)]',
        text: 'text-[color:var(--pf-s1)]',
        color: '#2a78d6',
    },
}

/** The alert kinds of docs/monitoring.md §3. */
export const EVENT_KIND_LABELS: Record<string, string> = {
    agent_offline: 'قطع ارتباط عامل',
    cpu_high: 'مصرف بالای CPU',
    cpu_pressure: 'فشار CPU',
    mem_low: 'حافظه‌ی کم',
    mem_pressure: 'فشار حافظه',
    swap_thrash: 'فعالیت شدید swap',
    no_swap: 'بدون swap',
    oom_kill: 'OOM kill',
    disk_full: 'پر شدن دیسک',
    disk_growth: 'رشد سریع دیسک',
    net_errors: 'خطای شبکه',
    tcp_retrans: 'ارسال مجدد TCP',
    conntrack: 'جدول conntrack',
    container_down: 'توقف کانتینر',
    container_restart: 'ری‌استارت کانتینر',
    container_oom: 'OOM کانتینر',
    service_failed: 'خرابی سرویس',
    check_failed: 'شکست بررسی',
    node_down: 'قطع نود مرزبان',
    cert_expiry: 'انقضای گواهی',
    reboot_detected: 'ری‌بوت سرور',
    agent_version: 'تغییر نسخه‌ی عامل',
    panel_gap: 'وقفه در دریافت اطلاعات پنل',
}

/** The Telegram level of a rule (`notify` in the rule settings). */
export const NOTIFY_LEVELS: { key: MonNotifyLevel; label: string }[] = [
    { key: 'all', label: 'همه پیام‌ها' },
    { key: 'critical', label: 'فقط بحرانی' },
    { key: 'none', label: 'بدون پیام (فقط در پنل)' },
]

export function notifyLabel(level: string): string {
    return NOTIFY_LEVELS.find((l) => l.key === level)?.label ?? level
}

/** The title of a rule in the rule editor, where the event name alone is too terse. */
export const RULE_TITLES: Record<string, string> = {
    cpu_high: 'مصرف CPU (درصد استفاده)',
    cpu_pressure: 'فشار CPU (PSI)',
}

/** One line of help under a rule's title. */
export const RULE_HELP: Record<string, string> = {
    cpu_high: 'درصد مصرف CPU که باید به‌طور پیوسته از این مقدار بالاتر بماند',
    cpu_pressure: 'PSI: درصد زمانی که پردازه‌ها منتظر CPU مانده‌اند؛ روی سرورهای پرمصرف مقدار ۵۰–۷۰٪ می‌تواند عادی باشد',
}

export const EVENT_KINDS = Object.keys(EVENT_KIND_LABELS)

export function kindLabel(kind: string): string {
    return EVENT_KIND_LABELS[kind] ?? kind
}

/** Common systemd units offered when editing a watchlist. */
export const SERVICE_SUGGESTIONS = [
    'docker',
    'containerd',
    'nginx',
    'caddy',
    'mysql',
    'mariadb',
    'postgresql',
    'ssh',
    'fail2ban',
    'marzban',
    'x-ui',
]

/** Hard limits of the history API. */
export const MAX_SERIES = 8
export const MAX_POINTS = 2000
