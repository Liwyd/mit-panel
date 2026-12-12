import type { CustomerRow, CustomersReport, CustomerTrendPoint } from '@/lib/api'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { cn } from '@/lib/utils'
import { fa } from '../profit/format'
import { Num } from '../profit/parts'
import { amountText, dateText, NO_DATA, pctText, signed } from './customerData'
import { HealthBadge, NoData } from './parts'

/** Twelve months of one figure as bars; a month with no data is an empty slot, not a zero. */
function MiniBars({
    points,
    pick,
    unit,
    color,
}: {
    points: CustomerTrendPoint[]
    pick: (p: CustomerTrendPoint) => number | null
    unit: string
    color: string
}) {
    const max = Math.max(1, ...points.map((p) => pick(p) ?? 0))
    return (
        <div>
            <div className="flex h-16 items-end gap-1" dir="ltr">
                {points.map((p) => {
                    const value = pick(p)
                    const tip = value === null ? `${p.label_fa}: ${NO_DATA}` : `${p.label_fa}: ${fa(value)} ${unit}`
                    return (
                        <div key={p.key} className="flex h-full min-w-0 flex-1 items-end" title={tip} aria-label={tip}>
                            {value === null ? (
                                <div className="h-full w-full rounded-sm border border-dashed border-border" />
                            ) : (
                                <div
                                    className="w-full rounded-sm"
                                    style={{ height: `${Math.max(value > 0 ? 4 : 1, (Math.max(value, 0) / max) * 100)}%`, background: color }}
                                />
                            )}
                        </div>
                    )
                })}
            </div>
            <div className="pf-caption mt-1 flex justify-between text-muted-foreground" dir="ltr">
                <span>{points[0]?.label_fa}</span>
                <span>{points[points.length - 1]?.label_fa}</span>
            </div>
        </div>
    )
}

export function CustomerDetail({
    customer,
    report,
    onClose,
}: {
    customer: CustomerRow | null
    report: CustomersReport
    onClose: () => void
}) {
    return (
        <Dialog open={customer !== null} onOpenChange={(open) => !open && onClose()}>
            <DialogContent dir="rtl" lang="fa" className="profit-page max-w-2xl">
                {customer && (
                    <>
                        <DialogHeader className="space-y-2 text-start">
                            <DialogTitle className="flex flex-wrap items-center gap-2 text-xl font-black">
                                {customer.username}
                                <HealthBadge health={customer.health} label={customer.health_label} />
                                {customer.payment_risk && (
                                    <span className="rounded-full bg-destructive/15 px-2.5 py-0.5 text-xs font-bold text-destructive">
                                        ریسک پرداخت
                                    </span>
                                )}
                            </DialogTitle>
                            <DialogDescription className="pf-body leading-relaxed text-foreground">
                                {customer.insight}
                            </DialogDescription>
                        </DialogHeader>

                        {customer.health_reasons.length > 0 && (
                            <div>
                                <h3 className="pf-body mb-1 font-bold">چرا این وضعیت؟</h3>
                                <ul className="pf-body list-disc space-y-1 ps-5 text-muted-foreground">
                                    {customer.health_reasons.map((reason) => (
                                        <li key={reason}>{reason}</li>
                                    ))}
                                </ul>
                            </div>
                        )}
                        {customer.payment_note && (
                            <p className="pf-body rounded-lg border border-destructive/40 bg-destructive/5 p-3 text-destructive">
                                {customer.payment_note}
                            </p>
                        )}

                        <dl className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                            <div>
                                <dt className="pf-caption text-muted-foreground">موجودی فعلی</dt>
                                <dd className="pf-body font-bold">
                                    {customer.remaining_gb === null ? (
                                        <NoData />
                                    ) : (
                                        <>
                                            <Num>{fa(customer.remaining_gb)}</Num> گیگ
                                        </>
                                    )}
                                </dd>
                            </div>
                            <div>
                                <dt className="pf-caption text-muted-foreground">آخرین خرید</dt>
                                <dd className="pf-body font-bold">{customer.last_purchase_at ? dateText(customer.last_purchase_at) : <NoData />}</dd>
                            </div>
                            <div>
                                <dt className="pf-caption text-muted-foreground">بدهی باز</dt>
                                <dd className="pf-body font-bold">
                                    <Num>{fa(customer.debt)}</Num> تومان
                                </dd>
                            </div>
                        </dl>

                        <div>
                            <h3 className="pf-body mb-1 font-bold">
                                {report.month.label_fa}
                                {report.month.mtd ? ' (تا امروز)' : ''} در برابر {report.compare.label_fa}
                            </h3>
                            <Table>
                                <TableHeader>
                                    <TableRow className="hover:bg-transparent">
                                        {['شاخص', 'اکنون', 'مقایسه', 'تغییر', 'درصد'].map((h, i) => (
                                            <TableHead key={h} className={cn('pf-caption whitespace-nowrap px-2 font-bold', i > 0 ? 'text-end' : 'text-start')}>
                                                {h}
                                            </TableHead>
                                        ))}
                                    </TableRow>
                                </TableHeader>
                                <TableBody>
                                    {report.metric_labels.map((m) => {
                                        const ch = customer.metrics[m.key]
                                        const cell = (v: number | null) => (v === null ? <NoData /> : <Num>{amountText(v, m.unit)}</Num>)
                                        return (
                                            <TableRow key={m.key}>
                                                <TableCell className="pf-caption px-2 font-bold">{m.label_fa}</TableCell>
                                                <TableCell className="pf-caption px-2 text-end">{cell(ch.cur)}</TableCell>
                                                <TableCell className="pf-caption px-2 text-end">{cell(ch.prev)}</TableCell>
                                                <TableCell className="pf-caption px-2 text-end">
                                                    {ch.abs === null ? <NoData /> : <Num>{signed(ch.abs, amountText(Math.abs(ch.abs), m.unit))}</Num>}
                                                </TableCell>
                                                <TableCell
                                                    className={cn(
                                                        'pf-caption px-2 text-end font-bold',
                                                        ch.pct !== null && ch.pct > 0 && ch.cls !== 'stable' && 'text-[color:var(--pf-positive)]',
                                                        ch.pct !== null && ch.pct < 0 && ch.cls !== 'stable' && 'text-destructive'
                                                    )}
                                                >
                                                    {ch.state === 'ok' && ch.pct !== null ? (
                                                        <Num>{pctText(ch.pct)}</Num>
                                                    ) : ch.state === 'new' ? (
                                                        'جدید'
                                                    ) : ch.state === 'insufficient' ? (
                                                        <NoData />
                                                    ) : (
                                                        <span className="font-normal text-muted-foreground">—</span>
                                                    )}
                                                </TableCell>
                                            </TableRow>
                                        )
                                    })}
                                </TableBody>
                            </Table>
                        </div>

                        <div className="grid gap-4 sm:grid-cols-2">
                            <div>
                                <h3 className="pf-body mb-2 font-bold">درآمد، ۱۲ ماه اخیر (تومان)</h3>
                                <MiniBars points={customer.trend} pick={(p) => p.revenue} unit="تومان" color="var(--pf-s1)" />
                            </div>
                            <div>
                                <h3 className="pf-body mb-2 font-bold">مصرف، ۱۲ ماه اخیر (گیگ)</h3>
                                <MiniBars points={customer.trend} pick={(p) => p.consumption_gb} unit="گیگ" color="var(--pf-s3)" />
                            </div>
                        </div>
                        {customer.trend.every((p) => p.consumption_gb === null) && (
                            <p className="pf-caption text-muted-foreground">
                                آمار مصرف از {report.coverage_fa.consumption_from ?? 'هنوز'} ثبت می‌شود؛ ماه‌های پیش از آن «داده کافی نیست» است.
                            </p>
                        )}
                    </>
                )}
            </DialogContent>
        </Dialog>
    )
}
