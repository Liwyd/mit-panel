import { useEffect, useState } from 'react'
import { resellerAPI } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import type { ResellerBilling, ResellerInvoice } from '@/types'
import { fa, faDec } from '../profit/format'
import { Money, Num, Quiet, SectionCard, SkeletonCard } from '../profit/parts'
import { faDate, parseServerDate } from './format'
import { Chip, failure } from './parts'

function InvoiceStatus({ invoice, now }: { invoice: ResellerInvoice; now: number }) {
    if (invoice.status === 'paid') return <Chip tone="ok">پرداخت‌شده</Chip>
    if (invoice.status === 'cancelled') return <Chip tone="muted">لغوشده</Chip>
    const due = parseServerDate(invoice.due_at)
    if (due && due.getTime() < now) return <Chip tone="bad">سررسید گذشته</Chip>
    return <Chip tone="warn">در انتظار پرداخت</Chip>
}

const gbOfInvoice = (i: ResellerInvoice) => i.usage_gb || i.traffic_gb || 0

const TH = 'h-11 px-3 text-start text-xs font-bold'
const TD = 'px-3 py-3 text-sm'

const SUBTITLES: Record<ResellerBilling, string> = {
    billed_later: 'حجمی که به ادمین‌هایتان داده‌اید، هر هفته یک‌جا برایتان فاکتور می‌شود. پرداخت از طریق ربات تلگرام است.',
    prepaid: 'حجمی که می‌دهید از حجم خودتان کم می‌شود و فاکتور تازه‌ای ندارد؛ حجم‌هایی که پیش‌تر داده‌اید یک بار فاکتور می‌شوند. پرداخت از طریق ربات تلگرام است.',
    metered: 'صورتحساب شما هر هفته بر اساس مصرف واقعی صادر می‌شود. پرداخت از طریق ربات تلگرام است.',
}

export function InvoicesSection({ billing = 'billed_later' }: { billing?: ResellerBilling }) {
    const [invoices, setInvoices] = useState<ResellerInvoice[] | null>(null)
    const [failed, setFailed] = useState<string | null>(null)
    const [attempt, setAttempt] = useState(0)
    // One reading of the clock for the whole list, taken when the page opens.
    const [now] = useState(() => Date.now())

    useEffect(() => {
        let live = true
        resellerAPI
            .invoices()
            .then((list) => {
                if (!live) return
                setInvoices(list)
                setFailed(null)
            })
            .catch((err) => live && setFailed(failure(err, 'دریافت فاکتورها انجام نشد')))
        return () => {
            live = false
        }
    }, [attempt])

    return (
        <SectionCard
            title={billing === 'prepaid' ? 'فاکتورهای شما از MIT' : 'فاکتورهای هفتگی از MIT'}
            subtitle={SUBTITLES[billing] ?? SUBTITLES.billed_later}
        >
            {invoices === null && !failed && <SkeletonCard height="8rem" />}
            {failed && invoices === null && (
                <>
                    <Quiet>{failed}</Quiet>
                    <div className="flex justify-center">
                        <Button variant="outline" onClick={() => setAttempt((n) => n + 1)}>
                            تلاش دوباره
                        </Button>
                    </div>
                </>
            )}
            {invoices !== null && invoices.length === 0 && <Quiet>هنوز فاکتوری برایتان صادر نشده است.</Quiet>}
            {invoices !== null && invoices.length > 0 && (
                <>
                    <ul className="space-y-3 md:hidden">
                        {invoices.map((inv) => (
                            <li key={inv.id} className="space-y-2 rounded-xl border p-3.5">
                                <div className="flex items-center justify-between gap-2">
                                    <span className="text-sm font-bold">{faDate(inv.created_at)}</span>
                                    <InvoiceStatus invoice={inv} now={now} />
                                </div>
                                <div className="flex items-baseline justify-between gap-2 text-sm">
                                    <span className="text-muted-foreground">
                                        <Num>{faDec(gbOfInvoice(inv))}</Num> گیگ
                                    </span>
                                    <Money value={inv.amount} className="font-bold" />
                                </div>
                                {inv.status === 'pending' && inv.due_at && (
                                    <div className="pf-caption text-muted-foreground">سررسید: {faDate(inv.due_at)}</div>
                                )}
                            </li>
                        ))}
                    </ul>
                    <div className="hidden md:block">
                        <Table>
                            <TableHeader>
                                <TableRow className="hover:bg-transparent">
                                    <TableHead className={TH}>تاریخ</TableHead>
                                    <TableHead className={TH}>شماره</TableHead>
                                    <TableHead className={TH}>حجم</TableHead>
                                    <TableHead className={TH}>مبلغ</TableHead>
                                    <TableHead className={TH}>سررسید</TableHead>
                                    <TableHead className={TH}>وضعیت</TableHead>
                                </TableRow>
                            </TableHeader>
                            <TableBody>
                                {invoices.map((inv) => (
                                    <TableRow key={inv.id}>
                                        <TableCell className={TD}>{faDate(inv.created_at)}</TableCell>
                                        <TableCell className={TD}>
                                            <Num>{fa(inv.id)}</Num>
                                        </TableCell>
                                        <TableCell className={TD}>
                                            <Num>{faDec(gbOfInvoice(inv))}</Num> گیگ
                                        </TableCell>
                                        <TableCell className={TD}>
                                            <Money value={inv.amount} className="font-bold" />
                                        </TableCell>
                                        <TableCell className={TD}>
                                            {inv.status === 'paid' ? `پرداخت: ${faDate(inv.paid_at)}` : faDate(inv.due_at)}
                                        </TableCell>
                                        <TableCell className={TD}>
                                            <InvoiceStatus invoice={inv} now={now} />
                                        </TableCell>
                                    </TableRow>
                                ))}
                            </TableBody>
                        </Table>
                    </div>
                </>
            )}
        </SectionCard>
    )
}
