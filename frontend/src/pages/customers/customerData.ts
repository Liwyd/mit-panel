import type {
    CustomerChange,
    CustomerHealth,
    CustomerMetricKey,
    CustomerRow,
    CustomersReport,
} from '@/lib/api'
import { fa, faDec } from '../profit/format'

/** Most worrying first: the order of the filter chips and the summary. */
export const HEALTH_ORDER: CustomerHealth[] = [
    'churn_risk',
    'severe_drop',
    'inactive',
    'drop',
    'returned',
    'new',
    'stable',
    'growth',
    'strong_growth',
    'insufficient',
]

/** Badge colours: the app's own tokens plus the profit page's dataviz palette. */
export const HEALTH_TONE: Record<CustomerHealth, string> = {
    churn_risk: 'border-transparent bg-destructive text-destructive-foreground',
    severe_drop: 'border-transparent bg-destructive/20 text-destructive',
    drop: 'border-transparent bg-destructive/10 text-destructive',
    inactive: 'border-dashed border-destructive/50 bg-transparent text-destructive',
    returned: 'border-transparent bg-[color-mix(in_srgb,var(--pf-s1)_16%,transparent)] text-[color:var(--pf-s1)]',
    new: 'border-transparent bg-[color-mix(in_srgb,var(--pf-s1)_16%,transparent)] text-[color:var(--pf-s1)]',
    stable: 'border-border bg-transparent text-muted-foreground',
    growth: 'border-transparent bg-[color-mix(in_srgb,var(--pf-positive)_14%,transparent)] text-[color:var(--pf-positive)]',
    strong_growth: 'border-transparent bg-[color:var(--pf-positive)] text-white',
    insufficient: 'border-dashed border-border bg-transparent text-muted-foreground',
}

/** Metrics whose movement makes a customer's month "worth a look". */
export const MAIN_METRICS: CustomerMetricKey[] = [
    'revenue',
    'profit',
    'gb_sold',
    'credit_purchases',
    'consumption_gb',
    'users_active',
    'created',
]

export const NO_DATA = 'داده کافی نیست'

export function isMoving(change: CustomerChange): boolean {
    return change.state === 'new' || (change.state === 'ok' && change.cls !== 'stable')
}

/** «فقط تغییرات معنادار»: some main metric moved beyond the threshold. */
export function isSignificant(c: CustomerRow): boolean {
    return MAIN_METRICS.some((key) => isMoving(c.metrics[key]))
}

export type SortKey =
    | 'priority'
    | 'revenue_loss'
    | 'profit_loss'
    | 'pct_decline'
    | 'consumption_decline'
    | 'growth'

export const SORTS: { key: SortKey; label: string }[] = [
    { key: 'priority', label: 'اولویت توجه' },
    { key: 'revenue_loss', label: 'بیشترین افت درآمد' },
    { key: 'profit_loss', label: 'بیشترین افت سود' },
    { key: 'pct_decline', label: 'بیشترین افت درصدی' },
    { key: 'consumption_decline', label: 'بیشترین افت مصرف' },
    { key: 'growth', label: 'بیشترین رشد درآمد' },
]

/** The value a sort ranks by, smaller first; null (no data) sorts last. */
function sortValue(c: CustomerRow, key: SortKey): number | null {
    const m = c.metrics
    switch (key) {
        case 'priority':
            return -c.priority
        case 'revenue_loss':
            return m.revenue.abs
        case 'profit_loss':
            return m.profit.abs
        case 'consumption_decline':
            return m.consumption_gb.pct
        case 'growth':
            return m.revenue.abs === null ? null : -m.revenue.abs
        case 'pct_decline': {
            const pcts = (['revenue', 'gb_sold', 'consumption_gb'] as const)
                .map((k) => m[k].pct)
                .filter((v): v is number => v !== null)
            return pcts.length ? Math.min(...pcts) : null
        }
    }
}

export function sortCustomers(list: CustomerRow[], key: SortKey): CustomerRow[] {
    return [...list].sort((a, b) => {
        const left = sortValue(a, key)
        const right = sortValue(b, key)
        if (left === null && right === null) return a.username.localeCompare(b.username)
        if (left === null) return 1
        if (right === null) return -1
        return left === right ? a.username.localeCompare(b.username) : left - right
    })
}

/** "+۱۲٪" / "−۳۵٪": the minus is a real minus sign, not a hyphen. */
export function signed(value: number, text: string): string {
    return `${value > 0 ? '+' : value < 0 ? '−' : ''}${text}`
}

export function pctText(pct: number): string {
    return signed(Math.round(pct), `${fa(Math.abs(Math.round(pct)))}٪`)
}

export function amountText(value: number, unit: 'toman' | 'gb' | 'count'): string {
    return unit === 'gb' ? faDec(Math.round(value * 10) / 10) : fa(value)
}

const faDate = new Intl.DateTimeFormat('fa-IR-u-ca-persian', {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
    timeZone: 'Asia/Tehran',
})

export function dateText(iso: string | null): string {
    if (!iso) return '—'
    const at = new Date(iso)
    return Number.isNaN(at.getTime()) ? '—' : faDate.format(at)
}

/** A cell that could start a formula in Excel is prefixed so it stays text. */
function csvText(value: string): string {
    const safe = /^[=+\-@\t\r]/.test(value) ? `'${value}` : value
    return /[",\r\n]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe
}

/** The filtered set as CSV, with a UTF-8 BOM so Excel reads the Persian right. */
export function toCsv(customers: CustomerRow[], report: CustomersReport): string {
    const header = ['پنل', 'وضعیت', 'اولویت']
    for (const m of report.metric_labels) {
        header.push(
            `${m.label_fa} (${report.month.label_fa})`,
            `${m.label_fa} (${report.compare.label_fa})`,
            `${m.label_fa} تغییر`,
            `${m.label_fa} درصد`
        )
    }
    header.push('آخرین خرید', 'موجودی (گیگ)', 'بدهی (تومان)', 'ریسک پرداخت', 'تحلیل')
    const cell = (v: number | null) => (v === null ? '' : String(v))
    const lines = [header.map(csvText).join(',')]
    for (const c of customers) {
        const row = [csvText(c.username), csvText(c.health_label), String(c.priority)]
        for (const m of report.metric_labels) {
            const ch = c.metrics[m.key]
            row.push(cell(ch.cur), cell(ch.prev), cell(ch.abs), cell(ch.pct))
        }
        row.push(
            csvText(c.last_purchase_at ?? ''),
            cell(c.remaining_gb),
            String(c.debt),
            c.payment_risk ? 'بله' : 'خیر',
            csvText(c.insight)
        )
        lines.push(row.join(','))
    }
    return `\uFEFF${lines.join('\r\n')}\r\n`
}
