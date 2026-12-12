import { useMemo, useState } from 'react'
import type { CustomerMetricKey, CustomersReport } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { cn } from '@/lib/utils'
import { fa } from '../profit/format'
import { Num, Quiet, SectionCard } from '../profit/parts'
import { RankedBars, type RankedRow } from '../profit/RankedBars'
import { TipRow, TipTitle } from '../profit/useChartTip'
import { amountText, pctText, signed } from './customerData'

const UP = 'var(--pf-positive)'
const DOWN = 'hsl(var(--destructive))'
const SHOWN = 12
/** A bar is never drawn past this, so one +4,000% cannot flatten the rest. */
const PCT_CAP = 300

const PCT_METRICS: { key: CustomerMetricKey; label: string }[] = [
    { key: 'consumption_gb', label: 'مصرف' },
    { key: 'revenue', label: 'درآمد' },
    { key: 'gb_sold', label: 'حجم خریداری‌شده' },
    { key: 'profit', label: 'سود' },
    { key: 'created', label: 'کاربران ساخته‌شده' },
    { key: 'users_active', label: 'کاربران فعال' },
]

function ShowAll({ total, onToggle, expanded }: { total: number; onToggle: () => void; expanded: boolean }) {
    if (total <= SHOWN) return null
    return (
        <div className="mt-4 flex justify-center">
            <Button variant="ghost" size="sm" onClick={onToggle} className="text-muted-foreground">
                {expanded ? 'نمایش کمتر' : `نمایش همه (${fa(total)})`}
            </Button>
        </div>
    )
}

/** (a) % change of one metric per customer, green up and red down from a shared zero. */
export function ChangeChart({ report }: { report: CustomersReport }) {
    // Open on the first metric that actually has comparable data: consumption
    // history is short, and an empty chart on arrival reads as a broken page.
    const [metric, setMetric] = useState<CustomerMetricKey>(
        () =>
            PCT_METRICS.map((m) => m.key).find((key) =>
                report.customers.some((c) => c.metrics[key].state === 'ok')
            ) ?? 'revenue'
    )
    const [everyone, setEveryone] = useState(false)
    const [expanded, setExpanded] = useState(false)
    const label = PCT_METRICS.find((m) => m.key === metric)?.label ?? ''

    const { rows, total, skipped } = useMemo(() => {
        const comparable = report.customers.filter((c) => c.metrics[metric].state === 'ok')
        const beyond = comparable
            .filter((c) => everyone || c.metrics[metric].cls !== 'stable')
            .sort((a, b) => Math.abs(b.metrics[metric].pct ?? 0) - Math.abs(a.metrics[metric].pct ?? 0))
        const visible = expanded ? beyond : beyond.slice(0, SHOWN)
        const out: RankedRow[] = visible.map((c) => {
            const ch = c.metrics[metric]
            const pct = ch.pct ?? 0
            return {
                key: c.username,
                label: c.username,
                value: Math.max(-PCT_CAP, Math.min(PCT_CAP, pct)),
                display: <Num className={pct >= 0 ? 'text-[color:var(--pf-positive)]' : 'text-destructive'}>{pctText(pct)}</Num>,
                color: pct >= 0 ? UP : DOWN,
                tip: (
                    <>
                        <TipTitle>{c.username}</TipTitle>
                        <TipRow label={report.month.label_fa} value={amountText(ch.cur ?? 0, unitOf(report, metric))} />
                        <TipRow label={report.compare.label_fa} value={amountText(ch.prev ?? 0, unitOf(report, metric))} />
                        <TipRow label="تغییر" value={pctText(pct)} />
                    </>
                ),
            }
        })
        return { rows: out, total: beyond.length, skipped: report.customers.length - comparable.length }
    }, [report, metric, everyone, expanded])

    return (
        <SectionCard
            title="تغییر درصدی هر مشتری"
            subtitle={`${label}: ${report.month.label_fa}${report.month.mtd ? ' (تا امروز)' : ''} نسبت به ${report.compare.label_fa}`}
            action={
                <div className="flex flex-wrap items-center gap-2">
                    <Select value={metric} onValueChange={(v) => setMetric(v as CustomerMetricKey)} dir="rtl">
                        <SelectTrigger className="h-9 w-44" aria-label="شاخص نمودار">
                            <SelectValue />
                        </SelectTrigger>
                        <SelectContent dir="rtl">
                            {PCT_METRICS.map((m) => (
                                <SelectItem key={m.key} value={m.key}>
                                    {m.label}
                                </SelectItem>
                            ))}
                        </SelectContent>
                    </Select>
                    <button
                        type="button"
                        aria-pressed={everyone}
                        onClick={() => setEveryone((v) => !v)}
                        className={cn(
                            'pf-caption h-9 rounded-lg border border-input px-3 font-bold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                            everyone ? 'bg-muted text-foreground' : 'text-muted-foreground hover:text-foreground'
                        )}
                    >
                        با پایدارها
                    </button>
                </div>
            }
        >
            {rows.length === 0 ? (
                <Quiet>{skipped === report.customers.length ? 'برای این شاخص داده‌ی قابل مقایسه‌ای نیست.' : 'مشتری‌ای فراتر از آستانه تغییر نکرده است.'}</Quiet>
            ) : (
                <RankedBars rows={rows} ariaLabel={`تغییر درصدی ${label}`} />
            )}
            <ShowAll total={total} expanded={expanded} onToggle={() => setExpanded((v) => !v)} />
            {skipped > 0 && (
                <p className="pf-caption mt-3 text-muted-foreground">
                    <Num>{fa(skipped)}</Num> مشتری در این نمودار نیستند: پایه‌ی مقایسه صفر یا داده‌ی یکی از دو ماه موجود نیست.
                </p>
            )}
        </SectionCard>
    )
}

function unitOf(report: CustomersReport, key: CustomerMetricKey) {
    return report.metric_labels.find((m) => m.key === key)?.unit ?? 'count'
}

/** (b) How much each customer moved the month's revenue (or profit), in toman, biggest first. */
export function ContributionChart({ report }: { report: CustomersReport }) {
    const [metric, setMetric] = useState<'revenue' | 'profit'>('revenue')
    const [expanded, setExpanded] = useState(false)

    const { rows, total } = useMemo(() => {
        const moved = report.customers
            .filter((c) => (c.metrics[metric].abs ?? 0) !== 0)
            .sort((a, b) => Math.abs(b.metrics[metric].abs ?? 0) - Math.abs(a.metrics[metric].abs ?? 0))
        const out: RankedRow[] = (expanded ? moved : moved.slice(0, SHOWN)).map((c) => {
            const ch = c.metrics[metric]
            const abs = ch.abs ?? 0
            return {
                key: c.username,
                label: c.username,
                value: abs,
                display: <Num className={abs >= 0 ? 'text-[color:var(--pf-positive)]' : 'text-destructive'}>{signed(abs, fa(Math.abs(abs)))}</Num>,
                color: abs >= 0 ? UP : DOWN,
                tip: (
                    <>
                        <TipTitle>{c.username}</TipTitle>
                        <TipRow label={report.month.label_fa} value={fa(ch.cur ?? 0)} />
                        <TipRow label={report.compare.label_fa} value={fa(ch.prev ?? 0)} />
                        <TipRow label="تغییر (تومان)" value={signed(abs, fa(Math.abs(abs)))} />
                    </>
                ),
            }
        })
        return { rows: out, total: moved.length }
    }, [report, metric, expanded])

    return (
        <SectionCard
            title="سهم هر مشتری در تغییر"
            subtitle={`${metric === 'revenue' ? 'درآمد' : 'سود'} به تومان، مرتب بر اساس اثر`}
            action={
                <div role="group" aria-label="شاخص" className="flex h-9 rounded-lg border border-input bg-card p-0.5">
                    {([['revenue', 'درآمد'], ['profit', 'سود']] as const).map(([key, text]) => (
                        <button
                            key={key}
                            type="button"
                            aria-pressed={metric === key}
                            onClick={() => setMetric(key)}
                            className={cn(
                                'pf-caption rounded-md px-3 font-bold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                                metric === key ? 'bg-muted text-foreground' : 'text-muted-foreground hover:text-foreground'
                            )}
                        >
                            {text}
                        </button>
                    ))}
                </div>
            }
        >
            {rows.length === 0 ? <Quiet>تغییری در این شاخص ثبت نشده است.</Quiet> : <RankedBars rows={rows} ariaLabel="سهم مشتریان در تغییر" />}
            <ShowAll total={total} expanded={expanded} onToggle={() => setExpanded((v) => !v)} />
        </SectionCard>
    )
}
