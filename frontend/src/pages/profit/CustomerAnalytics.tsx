import { Fragment, useEffect, useMemo, useState } from 'react'
import { ChevronDown, Download } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { profitAPI } from '@/lib/api'
import { cn } from '@/lib/utils'
import { fa, faDec, parseNumber } from './format'
import { Num, Quiet, SectionCard, Skeleton, Stat } from './parts'
import { ActivityHeatmap, ChangeChart, CustomerPagination, TrendBars, changeColor, metricNumber, trendMetrics } from './CustomerCharts'
import {
    actions, filterCustomers, filterLabels, healthLabels, metricInfo, metricKeys, reportCsv, severityLabels, signalLabels, sortLabels,
    type Customer, type CustomerReport, type Filter, type Health, type Metric, type Period, type Sort,
} from './customerReport'

const dateFormat = new Intl.DateTimeFormat('fa-IR-u-ca-persian', { dateStyle: 'medium', timeZone: 'Asia/Tehran' })
const showDate = (epoch: number | null | undefined) => epoch == null ? '—' : dateFormat.format(epoch * 1000)
const confidence = { low: 'کم', medium: 'متوسط', high: 'زیاد' }
const pageSize = 12
const selectClass = 'h-10 w-full rounded-md border border-input bg-card px-2.5 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring'
const heading = 'تحلیل عملکرد و ریزش مشتریان'

function PeriodLabel({ period }: { period: Period }) {
    return <span>{period.label} {period.days > 0 && <span className="text-muted-foreground">({fa(period.days)} روز، تا {dateFormat.format(new Date(period.end_exclusive).getTime() - 1)})</span>}</span>
}

function HealthBadge({ customer }: { customer: Customer }) {
    const { category, priority } = customer.health
    const positive = ['strong_growth', 'growing', 'newly_active', 'reactivated'].includes(category)
    return (
        <span className={cn('inline-block whitespace-nowrap rounded px-2 py-1 text-xs font-bold',
            positive ? 'bg-emerald-500/15 text-emerald-800 dark:text-emerald-300' :
            priority >= 2 ? 'bg-destructive/15 text-destructive' : 'bg-muted text-muted-foreground')}>
            {healthLabels[category]}
        </span>
    )
}

function Delta({ row, metric }: { row: Customer; metric: Metric }) {
    const change = row.changes[metric]
    const signed = (value: number, metric: Metric) => (value > 0 ? '+' : '') + metricNumber(value, metric)
    const absolute = change.absolute == null ? '—' : signed(change.absolute, metric)
    const percent = change.percent == null ? severityLabels[change.severity] :
        `${change.percent > 0 ? '+' : ''}${faDec(change.percent)}٪`
    return (
        <span className={cn('whitespace-nowrap text-xs', changeColor(change.absolute, metric))} title={severityLabels[change.severity]}>
            {change.percent == null ? percent : <Num>{percent}</Num>}
            {change.absolute != null && <> <span className="text-muted-foreground">(<Num>{absolute}</Num>)</span></>}
        </span>
    )
}

function Summary({ report }: { report: CustomerReport }) {
    const { summary } = report
    const amount = (value: number | null) => value == null ? '—' : `${fa(value)} تومان`
    const count = (...classes: Health[]) => fa(classes.reduce((total, key) => total + (summary.classes[key] ?? 0), 0))
    const tiles = [
        ['زیراَدمین‌های بررسی‌شده', fa(summary.total)], ['در حال رشد', count('growing', 'strong_growth')],
        ['پایدار', count('stable')], ['در حال افت', count('declining', 'significant_decline', 'high_churn_risk', 'potentially_inactive')],
        ['ریسک بالای ریزش', count('high_churn_risk')], ['تازه فعال', count('newly_active')],
        ['فعالیت ازسرگرفته', count('reactivated')], ['داده ناکافی', count('insufficient')],
        ['افزایش درآمد مشتریان رو به رشد', amount(summary.growth_revenue)], ['کاهش درآمد مشتریان رو به افت', amount(summary.decline_revenue)],
        ['تغییر خالص درآمد', amount(summary.revenue_change)], ['تغییر خالص سود ناخالص', amount(summary.profit_change)],
    ]
    return <dl className="grid grid-cols-2 gap-3 lg:grid-cols-4 xl:grid-cols-6">
        {tiles.map(([label, value]) => <Stat className="rounded-lg border bg-muted/25 p-3" key={label} label={label}><Num>{value}</Num></Stat>)}
    </dl>
}

const eventLabels: Record<string, string> = {
    created: 'ایجاد کاربر', reset: 'بازنشانی مصرف', deleted: 'حذف کاربر', renewed: 'تمدید انقضا',
    quota_extended: 'افزایش سقف مصرف', disabled: 'غیرفعال‌شدن', reactivated: 'فعال‌شدن دوباره',
    expired: 'انقضا', transferred_in: 'انتقال ورودی', transferred_out: 'انتقال خروجی',
}

function Details({ row, report, metric }: { row: Customer; report: CustomerReport; metric: Metric }) {
    const [detailMetric, setDetailMetric] = useState(metric)
    const coverage = (record: Customer['coverage']['current']) =>
        record.coverage == null ? '—' : `${faDec(record.coverage * 100)}٪`
    const priorStreak = row.health.streak.declining || row.health.streak.growing
    const partialEvents = (Object.keys(row.coverage.current.observed_events ?? {}) as Metric[]).filter((key) => row.current[key] == null)
    return (
        <section className="space-y-5 rounded-lg border bg-muted/15 p-3 sm:p-5" aria-label={`جزئیات ${row.username}`}>
            <div className="space-y-2">
                <div className="flex flex-wrap items-center gap-2"><h4 className="font-bold">{row.username}</h4>
                    <HealthBadge customer={row} /><span className="text-xs text-muted-foreground">اطمینان {confidence[row.health.confidence]} · {fa(row.health.operational_pairs)} شاخص عملیاتی قابل مقایسه از ۴ شاخص</span></div>
                <p className="text-sm">{actions[row.health.category]}</p>
                {row.unresolved && <p className="text-sm text-muted-foreground">این سابقهٔ مالی به یک حساب فعلی با اطمینان قابل انتساب نیست.</p>}
                {priorStreak > 0 && <p className="text-sm">{fa(priorStreak)} تغییر ماهانهٔ پیاپی با {row.health.streak.declining ? 'افت' : 'رشد'} در دوره‌های کامل.</p>}
                <ul className="space-y-1 text-sm">
                    {row.health.evidence.map((key) => (
                        <li key={key} className="flex flex-wrap items-center gap-x-2">
                            <span>{metricInfo[key].label}</span>
                            <Num>{metricNumber(row.comparison[key], key)}</Num> ← <Num>{metricNumber(row.current[key], key)}</Num>
                            <Delta row={row} metric={key} />
                        </li>
                    ))}
                </ul>
                {row.health.signals.length > 0 && <ul className="list-inside list-disc space-y-1 text-sm">{row.health.signals.map((signal) => <li key={signal}>{signalLabels[signal]}</li>)}</ul>}
            </div>
            <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <Stat label="پوشش پایش بازه انتخابی">{coverage(row.coverage.current)}</Stat>
                <Stat label="پوشش پایش بازه مقایسه">{coverage(row.coverage.comparison)}</Stat>
                <Stat label="میانگین درآمد ماه‌های کامل">{metricNumber(row.averages.revenue, 'revenue')}</Stat>
                <Stat label="میانگین سود ماه‌های کامل">{metricNumber(row.averages.profit, 'profit')}</Stat>
            </dl>
            <p className="text-xs leading-relaxed text-muted-foreground">
                دفتر فروش: {row.coverage.current.ledger_complete ? 'بازه انتخابی پوشش دارد' : 'بازه انتخابی ناقص'}، {row.coverage.comparison.ledger_complete ? 'بازه مقایسه پوشش دارد' : 'بازه مقایسه ناقص'}.
                {row.coverage.current.first_at != null && ` نخستین نمونه در بازه انتخابی ${showDate(row.coverage.current.first_at)}.`}
                {row.current.consumption_gb == null && row.coverage.current.observed_gb != null && ` مصرف ثبت‌شده در نمونه‌های دورهٔ ناقص ${metricNumber(row.coverage.current.observed_gb, 'consumption_gb')}.`}
            </p>
            {row.coverage.current.legacy_balance_gb != null && <p className="text-xs text-muted-foreground">
                آخرین ماندهٔ ثبت‌شده در روز پایان بازه {metricNumber(row.coverage.current.legacy_balance_gb, 'balance_end')} · ساعت نمونهٔ تاریخی در دسترس نیست.
            </p>}
            {partialEvents.length > 0 && <p className="text-xs text-muted-foreground">
                ثبت‌شده در دورهٔ ناقص: {partialEvents.map((key) => `${metricInfo[key].label} ${fa(row.coverage.current.observed_events?.[key] ?? 0)}`).join('، ')}.
            </p>}
            <label className="grid w-fit gap-1 text-xs">شاخص روند مشتری
                <select className={selectClass} value={detailMetric} onChange={(event) => setDetailMetric(event.target.value as Metric)}>
                    {trendMetrics.map((key) => <option key={key} value={key}>{metricInfo[key].label}</option>)}
                </select>
            </label>
            <TrendBars rows={[row]} months={report.months} metric={detailMetric} />
            <div className="grid gap-3 lg:grid-cols-2">
                <div className="space-y-2"><h5 className="text-sm font-bold">خریدهای اخیر تا پایان بازه</h5>
                    {!row.purchases.length ? <p className="text-xs text-muted-foreground">خریدی در سابقهٔ بازیابی‌شده نیست.</p> :
                        <ul className="space-y-1 text-xs">{row.purchases.map((purchase, index) => (
                            <li key={`${purchase.at}-${index}`}>{showDate(purchase.at)} · {metricNumber(purchase.gb, 'purchased_gb')} · {metricNumber(purchase.amount, 'revenue')}</li>
                        ))}</ul>}
                </div>
                <div className="space-y-2"><h5 className="text-sm font-bold">فعالیت عملیاتی اخیر تا پایان بازه</h5>
                    {!row.events.length ? <p className="text-xs text-muted-foreground">رویدادی در سابقهٔ بازیابی‌شده نیست.</p> :
                        <ul className="space-y-1 text-xs">{row.events.map((event, index) => (
                            <li key={`${event.at}-${index}`}>{showDate(event.at)} · {eventLabels[event.kind]} · {event.source === 'mit' ? 'تأییدشده در MIT' : 'مشاهدهٔ مرزبان'}</li>
                        ))}</ul>}
                </div>
            </div>
            <div className="overflow-x-auto">
                <table className="w-full min-w-[35rem] text-start text-xs">
                    <thead><tr className="border-b">
                        <th scope="col" className="p-2 text-start">شاخص</th>
                        <th scope="col" className="p-2 text-start">{report.selected.label}</th>
                        <th scope="col" className="p-2 text-start">{report.comparison.label}</th>
                        <th scope="col" className="p-2 text-start">تغییر درصدی و مطلق</th>
                    </tr></thead>
                    <tbody>{metricKeys.map((key) => (
                        <tr className="border-b last:border-b-0" key={key}>
                            <th scope="row" className="p-2 text-start font-medium">{metricInfo[key].label}</th>
                            <td className="p-2"><Num>{metricNumber(row.current[key], key)}</Num></td>
                            <td className="p-2"><Num>{metricNumber(row.comparison[key], key)}</Num></td>
                            <td className="p-2"><Delta row={row} metric={key} /></td>
                        </tr>
                    ))}</tbody>
                </table>
            </div>
        </section>
    )
}

function exportReport(report: CustomerReport, rows: Customer[]) {
    const url = URL.createObjectURL(new Blob([reportCsv(report, rows)], { type: 'text/csv;charset=utf-8' }))
    const link = document.createElement('a')
    link.href = url
    link.download = `customer-analytics-${report.selected.key}-vs-${report.comparison.key}.csv`
    link.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function reportKey(month: string, comparison: string | null, trend: number, revision: number) {
    return [month, comparison, trend, revision].join('|')
}

export function CustomerAnalytics({ month, months, refresh }: { month: string; months: { key: string; label_fa: string }[]; refresh: number }) {
    const [comparison, setComparison] = useState<string | null>(null)
    const [customMonth, setCustomMonth] = useState('')
    const [custom, setCustom] = useState(false)
    const [trend, setTrend] = useState(12)
    const [retry, setRetry] = useState(0)
    const [loaded, setLoaded] = useState<{ key: string; report: CustomerReport | null } | null>(null)
    const baseline = month === comparison ? null : comparison
    const key = reportKey(month, baseline, trend, refresh + retry)
    useEffect(() => {
        if (!month) return
        const controller = new AbortController()
        profitAPI.customers(month, baseline, trend, controller.signal).then((report) => {
            if (!controller.signal.aborted) setLoaded({ key, report })
        }).catch(() => {
            if (!controller.signal.aborted) setLoaded({ key, report: null })
        })
        return () => controller.abort()
    }, [month, baseline, trend, key])
    const match = customMonth.trim().match(/^([\d۰-۹٠-٩]{4})-([\d۰-۹٠-٩]{1,2})$/)
    const parsedMonth = match && `${parseNumber(match[1])}-${String(parseNumber(match[2])).padStart(2, '0')}`
    const validMonth = parsedMonth && /^1[2-6][0-9]{2}-(0[1-9]|1[0-2])$/.test(parsedMonth)
        && parsedMonth <= (months[0]?.key ?? month) && parsedMonth !== month
    return (
        <SectionCard title={heading}>
            <div className="mb-4 flex flex-wrap items-end gap-3">
                <label className="grid gap-1 text-xs">
                    ماه مقایسه
                    <select className={selectClass} value={custom ? 'custom' : baseline ?? 'previous'}
                        onChange={(event) => {
                            const value = event.target.value
                            setCustom(value === 'custom')
                            if (value !== 'custom') setComparison(value === 'previous' ? null : value)
                        }}>
                        <option value="previous">ماه تقویمی قبل</option>
                        {months.filter((period) => period.key !== month).map((period) => <option value={period.key} key={period.key}>{period.label_fa}</option>)}
                        {baseline && !months.some((period) => period.key === baseline) && <option value={baseline}>{baseline}</option>}
                        <option value="custom">ماه دلخواه</option>
                    </select>
                </label>
                {custom && (
                    <form className="flex items-end gap-2" onSubmit={(event) => {
                        event.preventDefault()
                        if (validMonth) { setComparison(parsedMonth); setCustom(false) }
                    }}>
                        <label className="grid gap-1 text-xs">سال و ماه شمسی<Input dir="ltr" value={customMonth} placeholder="1405-07" onChange={(event) => setCustomMonth(event.target.value)} /></label>
                        <Button type="submit" variant="outline" disabled={!validMonth}>مقایسه</Button>
                    </form>
                )}
                <label className="grid gap-1 text-xs">طول روند ماهانه
                    <select className={selectClass} value={trend} onChange={(event) => setTrend(Number(event.target.value))}>
                        {[3, 6, 12].map((length) => <option key={length} value={length}>{fa(length)} ماه</option>)}
                    </select>
                </label>
            </div>
            {loaded?.key !== key ? <Skeleton className="h-52 w-full" /> : loaded.report ?
                <Report report={loaded.report} /> : (
                    <div className="text-center"><Quiet>بارگذاری تحلیل مشتریان انجام نشد.</Quiet><Button variant="outline" onClick={() => setRetry(retry + 1)}>تلاش دوباره</Button></div>
                )}
        </SectionCard>
    )
}

function Report({ report }: { report: CustomerReport }) {
    const [search, setSearch] = useState('')
    const [filter, setFilter] = useState<Filter>('significant')
    const [health, setHealth] = useState<Health | 'all'>('all')
    const [metric, setMetric] = useState<Metric | 'all'>('all')
    const [sort, setSort] = useState<Sort>('revenue_loss')
    const [page, setPage] = useState(0)
    const [expanded, setExpanded] = useState<string | null>(null)
    const [selected, setSelected] = useState<string[]>([])
    const [trendMetric, setTrendMetric] = useState<Metric>('revenue')
    const [showCharts, setShowCharts] = useState(false)
    const filtered = useMemo(() => filterCustomers(report.customers, search, filter, metric, health, sort), [report, search, filter, metric, health, sort])
    const lastPage = Math.max(0, Math.ceil(filtered.length / pageSize) - 1)
    const activePage = Math.min(page, lastPage)
    const visible = filtered.slice(activePage * pageSize, (activePage + 1) * pageSize)
    const comparisonRows = selected.length ? selected.flatMap((id) => report.customers.filter((row) => row.id === id)) : visible.slice(0, 1)
    const columns = [...new Set<Metric>([...(metric === 'all' ? [] : [metric]), 'created', 'resets', 'active', 'consumption_gb', 'purchased_gb', 'revenue', 'profit'])]
    return (
        <div className="space-y-5">
            <div className="space-y-1 text-sm">
                <p><PeriodLabel period={report.selected} /> در برابر <PeriodLabel period={report.comparison} /></p>
                {report.matched_days && <p className="text-xs font-bold">{report.selected.days
                    ? `مقایسهٔ ماه‌تاامروز بر پایهٔ ${fa(report.selected.days)} روز کامل در هر دو ماه، به وقت تهران.`
                    : 'ماه جاری هنوز روز کاملی ندارد. مقایسه پس از نخستین روز کامل در دسترس است.'}</p>}
                <p className="text-xs leading-relaxed text-muted-foreground">
                    آغاز سابقهٔ دفتر فروش {showDate(report.coverage.ledger_since)} · شروع پایش کاربران {showDate(report.coverage.inventory_since)} · آخرین پایش {showDate(report.coverage.last_read)}.
                    بازنشانی و حذف از عملیات تأییدشدهٔ MIT شمرده می‌شوند. ساخت، انتقال و تغییر وضعیت می‌توانند بین دو پایش از دید خارج شوند.
                    زمان ثبت مصرف به نمونهٔ مرزبان وابسته است. وجه نقد مستند فقط دریافت‌های دارای سند را پوشش می‌دهد.
                </p>
            </div>
            <Summary report={report} />
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
                <label className="grid gap-1 text-xs">جستجوی مشتری<Input placeholder="نام زیراَدمین" value={search} onChange={(event) => { setSearch(event.target.value); setPage(0) }} /></label>
                <label className="grid gap-1 text-xs">تغییر (آستانه {faDec(report.threshold)}٪)
                    <select className={selectClass} value={filter} onChange={(event) => { setFilter(event.target.value as Filter); setPage(0) }}>
                        {(Object.keys(filterLabels) as Filter[]).map((key) => <option value={key} key={key}>{filterLabels[key]}</option>)}
                    </select>
                </label>
                <label className="grid gap-1 text-xs">شاخص
                    <select className={selectClass} value={metric} onChange={(event) => { setMetric(event.target.value as Metric | 'all'); setPage(0) }}>
                        <option value="all">همه شاخص‌ها</option>
                        {metricKeys.map((key) => <option value={key} key={key}>{metricInfo[key].label}</option>)}
                    </select>
                </label>
                <label className="grid gap-1 text-xs">وضعیت مشتری
                    <select className={selectClass} value={health} onChange={(event) => { setHealth(event.target.value as Health | 'all'); setPage(0) }}>
                        <option value="all">همه وضعیت‌ها</option>
                        {(Object.keys(healthLabels) as Health[]).map((key) => <option value={key} key={key}>{healthLabels[key]}</option>)}
                    </select>
                </label>
                <label className="grid gap-1 text-xs">مرتب‌سازی
                    <select className={selectClass} value={sort} onChange={(event) => { setSort(event.target.value as Sort); setPage(0) }}>
                        {(Object.keys(sortLabels) as Sort[]).map((key) => <option value={key} key={key}>{sortLabels[key]}</option>)}
                    </select>
                </label>
                <Button className="self-end gap-2" variant="outline" disabled={!filtered.length} onClick={() => exportReport(report, filtered)}><Download className="size-4" /> خروجی CSV</Button>
            </div>
            <p className="text-xs text-muted-foreground">{fa(filtered.length)} نتیجه · تا ۵ مشتری را برای نمودار مقایسه علامت بزنید.</p>
            {visible.length ? (
                <div className="space-y-3">
                    <div className="overflow-x-auto">
                        <table className="w-full text-start text-xs">
                            <thead><tr className="border-b">
                                <th scope="col" className="px-2 py-2 text-start">مشتری</th>
                                <th scope="col" className="px-2 py-2 text-start">وضعیت</th>
                                {columns.map((key) => <th scope="col" className={cn('min-w-24 px-2 py-2 text-start', key === columns[0] ? 'table-cell' : 'hidden xl:table-cell')} key={key}>{metricInfo[key].label}</th>)}
                                <th scope="col" className="hidden px-2 py-2 text-start lg:table-cell">آخرین خرید</th>
                                <th scope="col" className="hidden px-2 py-2 text-start lg:table-cell">آخرین فعالیت</th>
                            </tr></thead>
                            <tbody>
                                {visible.map((row) => (
                                    <Fragment key={row.id}>
                                        <tr className="border-b">
                                            <th scope="row" className="max-w-52 px-2 py-2 text-start">
                                                <div className="flex items-center gap-2">
                                                    <input type="checkbox" className="accent-primary" checked={selected.includes(row.id)}
                                                        disabled={selected.length === 5 && !selected.includes(row.id)}
                                                        aria-label={`مقایسهٔ ${row.username}`}
                                                        onChange={() => setSelected(selected.includes(row.id) ? selected.filter((id) => id !== row.id) : [...selected, row.id])} />
                                                    <button type="button" className="flex min-w-0 items-center gap-1 text-start font-bold hover:underline"
                                                        title={row.username} aria-expanded={expanded === row.id}
                                                        onClick={() => setExpanded(expanded === row.id ? null : row.id)}>
                                                        <span className="truncate">{row.username}</span><ChevronDown className={cn('size-3 shrink-0', expanded === row.id && 'rotate-180')} />
                                                    </button>
                                                </div>
                                            </th>
                                            <td className="p-2"><HealthBadge customer={row} /></td>
                                            {columns.map((key) => <td className={cn('p-2', key === columns[0] ? 'table-cell' : 'hidden xl:table-cell')} key={key}>
                                                <Num className="block whitespace-nowrap">{metricNumber(row.current[key], key)}</Num><Delta row={row} metric={key} />
                                            </td>)}
                                            <td className="hidden whitespace-nowrap p-2 lg:table-cell">{showDate(row.last_purchase)}</td>
                                            <td className="hidden whitespace-nowrap p-2 lg:table-cell">{showDate(row.last_activity)}</td>
                                        </tr>
                                        {expanded === row.id && <tr><td className="max-w-0 py-2" colSpan={columns.length + 4}><Details row={row} report={report} metric={trendMetric} /></td></tr>}
                                    </Fragment>
                                ))}
                            </tbody>
                        </table>
                    </div>
                    <CustomerPagination page={activePage} lastPage={lastPage} onPage={setPage} />
                </div>
            ) : <Quiet>مشتری‌ای با فیلترهای فعلی پیدا نشد. برای دیدن سابقه‌های ناقص یا بدون تغییر، همه مشتریان را انتخاب کنید.</Quiet>}
            <div className="space-y-4">
                <Button variant="outline" aria-expanded={showCharts} onClick={() => setShowCharts(!showCharts)}>{showCharts ? 'بستن نمودارهای مشتریان' : 'نمایش نمودارهای مشتریان'}</Button>
                {showCharts && (
                    <div className="grid gap-4 xl:grid-cols-2">
                        <section className="min-w-0 space-y-3 rounded-lg border p-4" aria-label="روند ماهانهٔ مشتریان">
                            <div className="flex flex-wrap items-end justify-between gap-2">
                                <h3 className="font-bold">مقایسهٔ روند ماهانه</h3>
                                <label className="grid gap-1 text-xs">شاخص نمودار
                                    <select className={selectClass} value={trendMetric} onChange={(event) => setTrendMetric(event.target.value as Metric)}>
                                        {trendMetrics.map((key) => <option key={key} value={key}>{metricInfo[key].label}</option>)}
                                    </select>
                                </label>
                            </div>
                            <TrendBars rows={comparisonRows} months={report.months} metric={trendMetric} />
                        </section>
                        <ChangeChart rows={filtered} metric={metric === 'all' ? trendMetric : metric} />
                        <section className="min-w-0 space-y-2 rounded-lg border p-4 xl:col-span-2" aria-label="نقشهٔ فعالیت مشتریان">
                            <h3 className="font-bold">نقشهٔ فعالیت · {metricInfo[trendMetric].label}</h3>
                            <p className="text-xs text-muted-foreground">ردیف‌های همین صفحه؛ رنگ بر اساس تغییر از ماه قبلی است. ماه جاری فقط روزهای کامل را نشان می‌دهد.</p>
                            <ActivityHeatmap rows={visible} months={report.months} metric={trendMetric} />
                        </section>
                    </div>
                )}
            </div>
        </div>
    )
}
