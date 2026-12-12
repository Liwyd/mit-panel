import { useEffect, useMemo, useState } from 'react'
import { Info } from 'lucide-react'
import { toast } from 'sonner'
import { customersAPI, type CustomerHealth, type CustomersReport } from '@/lib/api'
import { PageLayout } from '@/components/PageLayout'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { cn } from '@/lib/utils'
import { fa } from './profit/format'
import { Quiet, SectionCard, SkeletonCard } from './profit/parts'
import { ContributionChart, ChangeChart } from './customers/Charts'
import { CustomerDetail } from './customers/CustomerDetail'
import { CustomerTable } from './customers/CustomerTable'
import { SummaryTiles } from './customers/SummaryTiles'

const THRESHOLDS = [5, 10, 15, 20, 25]

interface Loaded {
    key: string
    data?: CustomersReport
    failed?: boolean
}

/** One line on what each source can and cannot say yet, so a dash is never a mystery. */
function coverageNotes(report: CustomersReport): string[] {
    const fa_ = report.coverage_fa
    return [
        fa_.consumption_from ? `آمار مصرف از ${fa_.consumption_from} ثبت شده است` : 'آمار مصرف هنوز ثبت نشده است',
        fa_.snapshots_from ? `آمار کاربران از ${fa_.snapshots_from} ثبت می‌شود` : 'آمار کاربران هنوز ثبت نشده است',
        fa_.mutations_from
            ? `ریست و حذف کاربر از ${fa_.mutations_from} شمرده می‌شود`
            : 'ریست و حذف کاربر هنوز شمرده نمی‌شود',
        'کاربران ساخته‌شده فقط کاربران موجود را می‌شمارد و حداقل مقدار است',
    ]
}

export function CustomersPage() {
    const [month, setMonth] = useState<string | null>(null)
    const [compare, setCompare] = useState<string | null>(null)
    const [reload, setReload] = useState(0)
    const [loaded, setLoaded] = useState<Loaded | null>(null)
    const [lastGood, setLastGood] = useState<CustomersReport | null>(null)
    const [health, setHealth] = useState<CustomerHealth[]>([])
    const [open, setOpen] = useState<string | null>(null)

    const requestKey = `${month ?? ''}|${compare ?? ''}|${reload}`
    useEffect(() => {
        const controller = new AbortController()
        customersAPI
            .report(month, compare, controller.signal)
            .then((data) => {
                setLastGood(data)
                setLoaded({ key: requestKey, data })
            })
            .catch(() => {
                if (!controller.signal.aborted) setLoaded({ key: requestKey, failed: true })
            })
        return () => controller.abort()
    }, [month, compare, requestKey])

    const loading = loaded?.key !== requestKey
    const data = lastGood
    const failedWhole = loaded?.key === requestKey && loaded.failed === true && lastGood === null
    const initial = data === null
    const customer = useMemo(() => data?.customers.find((c) => c.username === open) ?? null, [data, open])

    const thresholds = useMemo(
        () => (data && !THRESHOLDS.includes(data.threshold) ? [...THRESHOLDS, data.threshold].sort((a, b) => a - b) : THRESHOLDS),
        [data]
    )

    const chooseMonth = (value: string) => {
        setMonth(value)
        // Keep a compare month the user picked, unless it is now the month itself.
        if (compare === value) setCompare(null)
    }

    const saveThreshold = (value: number) => {
        customersAPI
            .setThreshold(value)
            .then(() => setReload((n) => n + 1))
            .catch(() => toast.error('ذخیره‌ی آستانه انجام نشد'))
    }

    if (failedWhole) {
        return (
            <PageLayout>
                <div dir="rtl" lang="fa" className="profit-page p-4 md:p-6">
                    <SectionCard title="تحلیل مشتریان">
                        <Quiet>بارگذاری گزارش مشتریان انجام نشد.</Quiet>
                        <div className="flex justify-center">
                            <Button variant="outline" onClick={() => setReload((n) => n + 1)}>
                                تلاش دوباره
                            </Button>
                        </div>
                    </SectionCard>
                </div>
            </PageLayout>
        )
    }

    return (
        <PageLayout>
            <div dir="rtl" lang="fa" className="profit-page mx-auto w-full max-w-[1400px] space-y-5 p-4 md:space-y-6 md:p-6">
                <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
                    <div>
                        <div className="flex flex-wrap items-center gap-3">
                            <h1 className="text-2xl font-black tracking-normal md:text-3xl">تحلیل مشتریان</h1>
                            {data?.month.mtd && (
                                <Badge variant="gold" title="ماه جاری با همان بخش از ماه مقایسه سنجیده می‌شود">
                                    تا امروز
                                </Badge>
                            )}
                        </div>
                        <p className="pf-body text-muted-foreground">
                            عملکرد و ماندگاری هر مشتری: مصرف، خرید و درآمد یک ماه در برابر ماه دیگر
                        </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2 sm:gap-3">
                        <Select value={data?.month.key ?? month ?? ''} onValueChange={chooseMonth} disabled={!data} dir="rtl">
                            <SelectTrigger className="w-40" aria-label="ماه">
                                <SelectValue placeholder="ماه" />
                            </SelectTrigger>
                            <SelectContent dir="rtl">
                                {(data?.months ?? []).map((m) => (
                                    <SelectItem key={m.key} value={m.key}>
                                        {m.label_fa}
                                    </SelectItem>
                                ))}
                            </SelectContent>
                        </Select>
                        <span className="pf-body text-muted-foreground">در برابر</span>
                        <Select value={data?.compare.key ?? compare ?? ''} onValueChange={setCompare} disabled={!data} dir="rtl">
                            <SelectTrigger className="w-40" aria-label="ماه مقایسه">
                                <SelectValue placeholder="ماه مقایسه" />
                            </SelectTrigger>
                            <SelectContent dir="rtl">
                                {(data?.months ?? [])
                                    .filter((m) => m.key !== data?.month.key)
                                    .map((m) => (
                                        <SelectItem key={m.key} value={m.key}>
                                            {m.label_fa}
                                        </SelectItem>
                                    ))}
                            </SelectContent>
                        </Select>
                        <Select
                            value={String(data?.threshold ?? 10)}
                            onValueChange={(v) => saveThreshold(Number(v))}
                            disabled={!data}
                            dir="rtl"
                        >
                            <SelectTrigger className="w-44" aria-label="آستانه تغییر">
                                <SelectValue />
                            </SelectTrigger>
                            <SelectContent dir="rtl">
                                {thresholds.map((t) => (
                                    <SelectItem key={t} value={String(t)}>
                                        آستانه تغییر {fa(t)}٪
                                    </SelectItem>
                                ))}
                            </SelectContent>
                        </Select>
                    </div>
                </div>

                <div className={cn('space-y-5 transition-opacity duration-150 md:space-y-6', loading && !initial && 'opacity-60')}>
                    {initial || !data ? (
                        <>
                            <div className="grid grid-cols-2 gap-3 md:grid-cols-6">
                                {Array.from({ length: 6 }, (_, i) => (
                                    <SkeletonCard key={i} compact height="7.5rem" />
                                ))}
                            </div>
                            <div className="grid gap-5 md:gap-6 xl:grid-cols-2">
                                <SkeletonCard height="22rem" />
                                <SkeletonCard height="22rem" />
                            </div>
                            <SkeletonCard height="30rem" />
                        </>
                    ) : (
                        <>
                            <p className="pf-caption flex items-start gap-2 text-muted-foreground">
                                <Info className="mt-1 h-3.5 w-3.5 shrink-0" />
                                <span>{coverageNotes(data).join(' · ')}</span>
                            </p>
                            <SummaryTiles report={data} selected={health} onPick={setHealth} />
                            <div className="grid gap-5 md:gap-6 xl:grid-cols-2">
                                <ChangeChart report={data} />
                                <ContributionChart report={data} />
                            </div>
                            <CustomerTable report={data} health={health} onHealthChange={setHealth} onOpen={(c) => setOpen(c.username)} />
                        </>
                    )}
                </div>
            </div>
            {data && <CustomerDetail customer={customer} report={data} onClose={() => setOpen(null)} />}
        </PageLayout>
    )
}
