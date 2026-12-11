import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { fa, faDec, monthName } from './format'
import { metricInfo, type Customer, type CustomerReport, type Metric } from './customerReport'
import { Num, Quiet } from './parts'
import { signedBarGeometry, signedBarScale } from './rankedBarsScale'

export const trendMetrics = ['created', 'resets', 'active', 'consumption_gb', 'purchased_gb', 'revenue', 'profit'] as const
const chartColors = ['bg-primary', 'bg-emerald-500', 'bg-amber-500', 'bg-sky-500', 'bg-violet-500']

export function metricNumber(value: number | null | undefined, metric: Metric): string {
    if (value == null) return '—'
    const { unit } = metricInfo[metric]
    switch (unit) {
        case 'gb': return `${faDec(value)} گیگ`
        case 'money': return `${fa(value)} تومان`
        case 'price': return `${faDec(value)} تومان/گیگ`
        case 'percent': return `${faDec(value)}٪`
        case 'day': return `${faDec(value)} روز`
        default: return faDec(value)
    }
}

export function changeColor(value: number | null, metric: Metric) {
    if (value == null || value === 0) return 'text-muted-foreground'
    const favorable = (value > 0) !== Boolean(metricInfo[metric].adverse)
    return favorable ? 'text-emerald-700 dark:text-emerald-400' : 'text-destructive'
}

export function TrendBars({ rows, months, metric }: { rows: Customer[]; months: CustomerReport['months']; metric: Metric }) {
    if (!rows.length) return <Quiet>یک یا چند مشتری را برای مقایسه انتخاب کنید.</Quiet>
    const values = rows.flatMap((row) => row.trend.map((point) => point.values[metric]))
    const measured = values.filter((value): value is number => value != null)
    if (!measured.length) return <Quiet>برای این شاخص در دوره‌های نمایش‌داده‌شده دادهٔ قابل مقایسه وجود ندارد.</Quiet>
    const high = Math.max(...measured, 0)
    const low = Math.min(...measured, 0)
    const span = high - low || 1
    const zero = high === low ? 100 : high / span * 100
    return (
        <div className="space-y-3">
            <div className="flex flex-wrap gap-3">
                {rows.map((row, i) => <span className="flex items-center gap-1.5 text-xs" key={row.id}><span className={cn('size-2.5 rounded-sm', chartColors[i])} />{row.username}</span>)}
            </div>
            <div className="overflow-x-auto">
                <div dir="ltr" className="grid min-w-max gap-2" style={{ gridTemplateColumns: `repeat(${months.length}, minmax(4.5rem, 1fr))` }}>
                    {[...months].reverse().map((period) => (
                        <div key={period.key} className="text-center">
                            <div className="relative flex h-28 items-stretch justify-center gap-0.5 border-b border-border bg-muted/40">
                                <div aria-hidden className="absolute inset-x-0 border-t border-border" style={{ top: `${zero}%` }} />
                                {rows.map((row, index) => {
                                    const value = row.trend.find((point) => point.key === period.key)?.values[metric]
                                    const label = `${row.username} · ${period.label} · ${metricNumber(value, metric)}`
                                    return (
                                        <div key={row.id} className="relative h-full min-w-2.5 basis-1/5" aria-label={label} title={label}>
                                            {value != null && <span className={cn('absolute inset-x-0 rounded-sm', chartColors[index])}
                                                style={{ top: `${value > 0 ? zero - value / span * 100 : Math.min(zero, 99)}%`, height: `${Math.max(Math.abs(value) / span * 100, 1)}%` }} />}
                                        </div>
                                    )
                                })}
                            </div>
                            <div dir="rtl" className="mt-1 whitespace-nowrap text-xs text-muted-foreground">{period.label}{period.partial && ` · ${fa(period.days)} روز`}</div>
                        </div>
                    ))}
                </div>
            </div>
        </div>
    )
}

type Mode = 'percent' | 'revenue' | 'profit'
const modes: Record<Mode, string> = { percent: 'درصد تغییر', revenue: 'سهم در تغییر درآمد', profit: 'سهم در تغییر سود' }

export function ChangeChart({ rows, metric }: { rows: Customer[]; metric: Metric }) {
    const [mode, setMode] = useState<Mode>('percent')
    const [page, setPage] = useState(0)
    const key = mode === 'percent' ? metric : mode
    const entries = rows.flatMap((row) => {
        const value = mode === 'percent' ? row.changes[key].percent : row.changes[key].absolute
        return value != null && value !== 0 ? [{ row, value }] : []
    }).sort((a, b) => Math.abs(b.value) - Math.abs(a.value))
    const pageSize = 10
    const lastPage = Math.max(0, Math.ceil(entries.length / pageSize) - 1)
    const visiblePage = Math.min(page, lastPage)
    const scale = signedBarScale(entries.map(({ value }) => value))
    return (
        <section className="min-w-0 space-y-3 rounded-lg border p-4" aria-label="نمودار تغییرات مشتریان">
            <h3 className="font-bold">تغییرات مشتریان</h3>
            <div className="flex flex-wrap gap-1" role="group" aria-label="نوع نمودار تغییرات">
                {(Object.keys(modes) as Mode[]).map((value) => (
                    <Button key={value} size="sm" variant={mode === value ? 'secondary' : 'ghost'} aria-pressed={mode === value}
                        onClick={() => { setMode(value); setPage(0) }}>{modes[value]}</Button>
                ))}
            </div>
            {mode === 'percent' && <p className="text-xs text-muted-foreground">{metricInfo[key].label}</p>}
            {entries.length === 0 ? <Quiet>تغییر قابل ترسیم برای این انتخاب وجود ندارد.</Quiet> : (
                <>
                    <div className="space-y-2.5">
                        {entries.slice(visiblePage * pageSize, (visiblePage + 1) * pageSize).map(({ row, value }) => {
                            const geometry = signedBarGeometry(value, scale)
                            const favorable = (value > 0) !== Boolean(metricInfo[key].adverse)
                            return (
                                <div key={row.id} className="grid gap-1" title={row.username}>
                                    <div className="flex items-center justify-between gap-2 text-xs">
                                        <span className="truncate">{row.username}</span>
                                        <Num className={changeColor(value, key)}>{mode === 'percent' ? `${faDec(value)}٪` : metricNumber(value, key)}</Num>
                                    </div>
                                    <div dir="ltr" className="relative h-2.5 rounded bg-muted" aria-hidden>
                                        <span className="absolute z-10 h-full border-s border-foreground/30" style={{ left: `${scale.zeroPercent}%` }} />
                                        <span className={cn('absolute h-full rounded-sm', favorable ? 'bg-emerald-500' : 'bg-destructive')}
                                            style={{ left: `${geometry.leftPercent}%`, width: `${geometry.widthPercent}%` }} />
                                    </div>
                                </div>
                            )
                        })}
                    </div>
                    <CustomerPagination page={visiblePage} lastPage={lastPage} onPage={setPage} />
                </>
            )}
        </section>
    )
}

export function CustomerPagination({ page, lastPage, onPage }: { page: number; lastPage: number; onPage: (page: number) => void }) {
    if (!lastPage) return null
    return (
        <div className="flex items-center justify-between gap-2 pt-2 text-xs">
            <Button size="sm" variant="outline" onClick={() => onPage(page - 1)} disabled={page === 0}>صفحه قبل</Button>
            <span>صفحه {fa(page + 1)} از {fa(lastPage + 1)}</span>
            <Button size="sm" variant="outline" onClick={() => onPage(page + 1)} disabled={page >= lastPage}>صفحه بعد</Button>
        </div>
    )
}

export function ActivityHeatmap({ rows, months, metric }: { rows: Customer[]; months: CustomerReport['months']; metric: Metric }) {
    if (!rows.length) return <Quiet>مشتری‌ای با فیلترهای فعلی پیدا نشد.</Quiet>
    const partial = new Set(months.filter((month) => month.partial).map((month) => month.key))
    return (
        <div className="overflow-x-auto">
            <table className="w-full border-separate border-spacing-1 text-xs">
                <thead><tr><th scope="col" className="text-start">مشتری</th>{[...months].reverse().map(({ key, label }) => <th scope="col" key={key} className="whitespace-nowrap px-1" title={label}>{monthName(key)} {fa(Number(key.split('-')[0]))}</th>)}</tr></thead>
                <tbody>
                    {rows.map((row) => (
                        <tr key={row.id}>
                            <th scope="row" className="max-w-40 truncate whitespace-nowrap px-1 text-start" title={row.username}>{row.username}</th>
                            {[...row.trend].reverse().map((point, index, history) => {
                                const value = point.values[metric]
                                const previous = history[index - 1]?.values[metric]
                                const delta = value == null || previous == null || partial.has(point.key) ? null : value - previous
                                return (
                                    <td key={point.key} className={cn('min-w-12 rounded px-1.5 py-1 text-center',
                                        delta == null || delta === 0 ? 'bg-muted text-muted-foreground' :
                                        delta > 0 ? 'bg-emerald-500/15 text-emerald-800 dark:text-emerald-300' : 'bg-destructive/15 text-destructive')}
                                        title={metricNumber(value, metric)}>
                                        <Num>{value == null ? '—' : faDec(value)}</Num>
                                    </td>
                                )
                            })}
                        </tr>
                    ))}
                </tbody>
            </table>
        </div>
    )
}
