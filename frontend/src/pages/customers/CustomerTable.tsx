import { useMemo, useState } from 'react'
import { ChevronLeft, ChevronRight, Download, Search } from 'lucide-react'
import type { CustomerHealth, CustomerRow, CustomersReport } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { cn } from '@/lib/utils'
import { fa } from '../profit/format'
import { Num, SectionCard } from '../profit/parts'
import { dateText, HEALTH_ORDER, isSignificant, SORTS, sortCustomers, toCsv, type SortKey } from './customerData'
import { DeltaCell, HealthBadge, NoData } from './parts'

const PAGE_SIZE = 20

/** `secondary` columns are the ones a phone drops; a tap on the row shows everything. */
const COLUMNS: { label: string; secondary?: boolean; numeric?: boolean }[] = [
    { label: 'پنل' },
    { label: 'وضعیت' },
    { label: 'مصرف', numeric: true },
    { label: 'حجم خرید', secondary: true, numeric: true },
    { label: 'درآمد', numeric: true },
    { label: 'سود', secondary: true, numeric: true },
    { label: 'ساخته‌شده', secondary: true, numeric: true },
    { label: 'آخرین خرید', secondary: true },
]

function download(name: string, text: string) {
    const url = URL.createObjectURL(new Blob([text], { type: 'text/csv;charset=utf-8' }))
    const link = document.createElement('a')
    link.href = url
    link.download = name
    document.body.appendChild(link)
    link.click()
    link.remove()
    URL.revokeObjectURL(url)
}

export function CustomerTable({
    report,
    health,
    onHealthChange,
    onOpen,
}: {
    report: CustomersReport
    health: CustomerHealth[]
    onHealthChange: (next: CustomerHealth[]) => void
    onOpen: (customer: CustomerRow) => void
}) {
    const [query, setQuery] = useState('')
    const [sort, setSort] = useState<SortKey>('priority')
    const [significant, setSignificant] = useState(true)
    const [page, setPage] = useState(1)

    const filtered = useMemo(() => {
        const needle = query.trim().toLowerCase()
        const kept = report.customers.filter(
            (c) =>
                (health.length === 0 || health.includes(c.health)) &&
                (!significant || isSignificant(c)) &&
                (!needle || c.username.toLowerCase().includes(needle))
        )
        return sortCustomers(kept, sort)
    }, [report.customers, health, significant, query, sort])

    const pages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE))
    const current = Math.min(page, pages)
    const visible = filtered.slice((current - 1) * PAGE_SIZE, current * PAGE_SIZE)
    const counts = report.summary.counts

    const toggleHealth = (key: CustomerHealth) => {
        onHealthChange(health.includes(key) ? health.filter((k) => k !== key) : [...health, key])
        setPage(1)
    }

    return (
        <SectionCard
            title="مشتریان"
            subtitle={`${fa(filtered.length)} از ${fa(report.customers.length)} مشتری`}
            action={
                <Button
                    variant="outline"
                    size="sm"
                    disabled={filtered.length === 0}
                    onClick={() =>
                        download(`customers-${report.month.key}-vs-${report.compare.key}.csv`, toCsv(filtered, report))
                    }
                    className="gap-2"
                >
                    <Download className="h-4 w-4" />
                    خروجی CSV
                </Button>
            }
        >
            <div className="space-y-4">
                <div className="flex flex-col gap-3 md:flex-row md:items-center">
                    <div className="relative w-full md:max-w-xs">
                        <Search className="pointer-events-none absolute start-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                        <Input
                            value={query}
                            onChange={(e) => {
                                setQuery(e.target.value)
                                setPage(1)
                            }}
                            placeholder="جستجوی پنل"
                            aria-label="جستجوی پنل"
                            className="ps-10"
                        />
                    </div>
                    <Select
                        value={sort}
                        onValueChange={(v) => {
                            setSort(v as SortKey)
                            setPage(1)
                        }}
                        dir="rtl"
                    >
                        <SelectTrigger className="w-full md:w-52" aria-label="مرتب‌سازی">
                            <SelectValue />
                        </SelectTrigger>
                        <SelectContent dir="rtl">
                            {SORTS.map((s) => (
                                <SelectItem key={s.key} value={s.key}>
                                    {s.label}
                                </SelectItem>
                            ))}
                        </SelectContent>
                    </Select>
                    <label className="pf-body flex cursor-pointer items-center gap-2 md:ms-auto">
                        <input
                            type="checkbox"
                            checked={significant}
                            onChange={(e) => {
                                setSignificant(e.target.checked)
                                setPage(1)
                            }}
                            className="h-4 w-4 accent-[hsl(var(--primary))]"
                        />
                        فقط تغییرات معنادار
                    </label>
                </div>

                <div className="flex flex-wrap gap-2" role="group" aria-label="فیلتر وضعیت">
                    <button
                        type="button"
                        aria-pressed={health.length === 0}
                        onClick={() => {
                            onHealthChange([])
                            setPage(1)
                        }}
                        className={cn(
                            'pf-caption rounded-full border px-3 py-1 font-bold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                            health.length === 0 ? 'border-foreground/40 bg-muted text-foreground' : 'border-border text-muted-foreground hover:text-foreground'
                        )}
                    >
                        همه <Num>{fa(report.customers.length)}</Num>
                    </button>
                    {HEALTH_ORDER.filter((key) => counts[key] > 0).map((key) => (
                        <button
                            key={key}
                            type="button"
                            aria-pressed={health.includes(key)}
                            onClick={() => toggleHealth(key)}
                            className={cn(
                                'pf-caption rounded-full border px-3 py-1 font-bold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                                health.includes(key) ? 'border-foreground/40 bg-muted text-foreground' : 'border-border text-muted-foreground hover:text-foreground'
                            )}
                        >
                            {report.health_labels[key]} <Num>{fa(counts[key])}</Num>
                        </button>
                    ))}
                </div>

                <Table>
                    <TableHeader>
                        <TableRow className="hover:bg-transparent">
                            {COLUMNS.map((col) => (
                                <TableHead
                                    key={col.label}
                                    className={cn(
                                        'pf-body whitespace-nowrap px-2 font-bold md:px-3',
                                        col.numeric ? 'text-end' : 'text-start',
                                        col.secondary && 'hidden md:table-cell'
                                    )}
                                >
                                    {col.label}
                                </TableHead>
                            ))}
                        </TableRow>
                    </TableHeader>
                    <TableBody>
                        {visible.map((c) => (
                            <TableRow
                                key={c.username}
                                tabIndex={0}
                                role="button"
                                aria-label={`جزئیات ${c.username}`}
                                onClick={() => onOpen(c)}
                                onKeyDown={(e) => {
                                    if (e.key === 'Enter' || e.key === ' ') {
                                        e.preventDefault()
                                        onOpen(c)
                                    }
                                }}
                                className="cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                            >
                                <TableCell className="pf-body whitespace-nowrap px-2 md:px-3 text-start font-bold">
                                    {c.username}
                                    {c.payment_risk && (
                                        <>
                                            <span
                                                className="ms-2 hidden rounded-full bg-destructive/15 px-2 py-px text-[0.6875rem] font-bold text-destructive sm:inline-block"
                                                title={c.payment_note ?? 'ریسک پرداخت'}
                                            >
                                                ریسک پرداخت
                                            </span>
                                            <span
                                                className="ms-1.5 inline-block h-2 w-2 rounded-full bg-destructive sm:hidden"
                                                title={c.payment_note ?? 'ریسک پرداخت'}
                                                aria-label="ریسک پرداخت"
                                            />
                                        </>
                                    )}
                                </TableCell>
                                <TableCell className="px-2 md:px-3 text-start">
                                    <HealthBadge health={c.health} label={c.health_label} />
                                </TableCell>
                                <TableCell className="pf-body px-2 md:px-3 text-end">
                                    <DeltaCell change={c.metrics.consumption_gb} unit="gb" />
                                </TableCell>
                                <TableCell className="pf-body hidden px-2 md:px-3 text-end md:table-cell">
                                    <DeltaCell change={c.metrics.gb_sold} unit="gb" />
                                </TableCell>
                                <TableCell className="pf-body px-2 md:px-3 text-end">
                                    <DeltaCell change={c.metrics.revenue} unit="toman" />
                                </TableCell>
                                <TableCell className="pf-body hidden px-2 md:px-3 text-end md:table-cell">
                                    <DeltaCell change={c.metrics.profit} unit="toman" />
                                </TableCell>
                                <TableCell className="pf-body hidden px-2 md:px-3 text-end md:table-cell">
                                    <DeltaCell change={c.metrics.created} unit="count" />
                                </TableCell>
                                <TableCell className="pf-body hidden whitespace-nowrap px-2 md:px-3 text-start md:table-cell">
                                    {c.last_purchase_at ? dateText(c.last_purchase_at) : <NoData />}
                                </TableCell>
                            </TableRow>
                        ))}
                        {visible.length === 0 && (
                            <TableRow className="hover:bg-transparent">
                                <TableCell colSpan={COLUMNS.length} className="pf-body py-8 text-center text-muted-foreground">
                                    {significant && report.customers.length > 0
                                        ? 'مشتری‌ای با تغییر معنادار پیدا نشد؛ «فقط تغییرات معنادار» را خاموش کنید.'
                                        : 'مشتری‌ای پیدا نشد.'}
                                </TableCell>
                            </TableRow>
                        )}
                    </TableBody>
                </Table>

                <div className="flex items-center justify-between gap-3">
                    <span className="pf-body text-muted-foreground">
                        صفحه <Num>{fa(current)}</Num> از <Num>{fa(pages)}</Num>
                    </span>
                    <div className="flex gap-2">
                        {/* In RTL the "previous" page is toward the right. */}
                        <Button variant="outline" size="sm" disabled={current <= 1} onClick={() => setPage(current - 1)} className="gap-1">
                            <ChevronRight className="h-4 w-4" />
                            قبلی
                        </Button>
                        <Button variant="outline" size="sm" disabled={current >= pages} onClick={() => setPage(current + 1)} className="gap-1">
                            بعدی
                            <ChevronLeft className="h-4 w-4" />
                        </Button>
                    </div>
                </div>
            </div>
        </SectionCard>
    )
}
