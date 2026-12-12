import { useMemo, useState } from 'react'
import { monitoringAPI } from '@/lib/api'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { cn } from '@/lib/utils'
import { Num, SectionCard } from '../../profit/parts'
import { DASH, fnum, formatPercent, formatRate, rateValue, RATE_UNITS, type RateUnit } from '../format'
import { HistoryChart, type SeriesSpec } from '../HistoryChart'
import { useAsync } from '../hooks'
import { Chip, Empty, ErrorState, Help } from '../parts'
import { TrafficBars } from '../TrafficBars'
import type { TabProps } from '../tabTypes'
import type { MonIface, MonRange } from '@/types'

const RETRANS: SeriesSpec[] = [{ metric: 'tcp_retrans_pct', label: 'ارسال مجدد TCP', color: 'var(--pf-s2)', area: true, band: true }]
const CONNS: SeriesSpec[] = [{ metric: 'tcp_estab', label: 'ESTABLISHED', color: 'var(--pf-s1)', area: true, band: true }]
const CONNTRACK: SeriesSpec[] = [{ metric: 'conntrack_pct', label: 'پر بودن conntrack', color: 'var(--pf-s1)', area: true }]
const ERRORS: SeriesSpec[] = [
    { metric: 'net_errs', label: 'خطا', color: 'var(--pf-s2)' },
    { metric: 'net_drops', label: 'بسته‌های حذف‌شده', color: 'var(--mon-c4)' },
]

const MARKERS = ['net_errors', 'tcp_retrans', 'conntrack', 'reboot_detected']

function trafficRange(range: MonRange): '24h' | '7d' | '30d' {
    if (range === '7d') return '7d'
    if (range === '30d' || range === '90d') return '30d'
    return '24h'
}

export function NetworkTab({ detail, range, events }: TabProps) {
    const [unit, setUnit] = useState<RateUnit>('mbps')
    const rate = useMemo<SeriesSpec[]>(
        () => [
            { metric: 'net_rx_bps', label: 'دریافت', color: 'var(--pf-s1)', area: true, map: (v: number) => rateValue(v, unit) },
            { metric: 'net_tx_bps', label: 'ارسال', color: 'var(--pf-s2)', area: true, map: (v: number) => rateValue(v, unit) },
        ],
        [unit]
    )
    const trafficKey = trafficRange(range)
    const traffic = useAsync(() => monitoringAPI.traffic(trafficKey, [detail.id]), `traffic:${detail.id}:${trafficKey}`, {
        keepPrevious: true,
    })
    const days = traffic.data?.servers?.find((s) => s.server_id === detail.id)?.days ?? []

    // The panel keeps no per-interface list; the default interface and the
    // host's qdisc / congestion control are what the agent reports as static.
    const ifaces: MonIface[] = detail.static?.ifaces_default ? [{ name: detail.static.ifaces_default }] : []
    const common = { serverId: detail.id, range, events, markerKinds: MARKERS }

    return (
        <div className="space-y-5 md:space-y-6">
            <HistoryChart
                {...common}
                title="پهنای باند لحظه‌ای"
                specs={rate}
                kind="plain"
                yMin={0}
                format={(v) => formatRate(v, unit)}
                unitLabel={unit === 'mbps' ? 'مگابیت بر ثانیه' : 'مگابایت بر ثانیه'}
                action={
                    <div role="group" aria-label="واحد پهنای باند" className="flex h-9 rounded-lg border border-input bg-card p-0.5">
                        {RATE_UNITS.map((u) => (
                            <button
                                key={u.key}
                                type="button"
                                aria-pressed={unit === u.key}
                                onClick={() => setUnit(u.key)}
                                className={cn(
                                    'pf-caption rounded-md px-3 font-bold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                                    unit === u.key ? 'bg-muted text-foreground' : 'text-muted-foreground hover:text-foreground'
                                )}
                            >
                                <Num>{u.label}</Num>
                            </button>
                        ))}
                    </div>
                }
                help="مگابیت بر ثانیه (Mbps) واحد معمول سرعت خط است؛ مگابایت بر ثانیه (MB/s) هشت برابر کوچک‌تر است (۸ Mbps = ۱ MB/s). این نرخ مجموع همه‌ی رابط‌های انتخاب‌شده است."
            />

            <SectionCard title="ترافیک روزانه" subtitle="مجموع دریافت و ارسال هر روز (گیگابایت / ترابایت)">
                {traffic.error && !traffic.data ? (
                    <ErrorState message={traffic.error} onRetry={traffic.reload} compact />
                ) : traffic.loading ? (
                    <div className="h-60 animate-pulse rounded-lg bg-muted" aria-busy="true" />
                ) : (
                    <div className={cn(traffic.stale && 'opacity-60')}>
                        <TrafficBars days={days} />
                    </div>
                )}
                <Help>مقدار هر روز از جمع بایت‌های واقعی منتقل‌شده ساخته می‌شود، نه از میانگین نرخ؛ روزها به وقت UTC تقسیم می‌شوند. روزی که عامل خاموش بوده بدون میله می‌ماند.</Help>
            </SectionCard>

            <div className="grid gap-5 md:gap-6 xl:grid-cols-2">
                <HistoryChart
                    {...common}
                    title="ارسال مجدد TCP (retransmit)"
                    specs={RETRANS}
                    kind="percent"
                    yMin={0}
                    thresholds={[{ value: 5, label: 'هشدار ۵٪', tone: 'warning' }]}
                    help="درصد بسته‌های TCP که چون به مقصد نرسیدند دوباره فرستاده شده‌اند. چند دهم درصد عادی است؛ ۵٪ و بالاتر یعنی افت بسته یا ازدحام و کندی تجربه‌ی کاربران."
                />
                <HistoryChart
                    {...common}
                    title="اتصال‌های TCP برقرار"
                    subtitle={detail.latest?.tcp_timewait != null ? `اکنون ${fnum(detail.latest.tcp_timewait)} اتصال در TIME_WAIT` : undefined}
                    specs={CONNS}
                    kind="plain"
                    yMin={0}
                    help="ESTABLISHED اتصال‌های بازِ فعال است. TIME_WAIT اتصال‌هایی است که تازه بسته شده و کرنل چند ثانیه نگهشان می‌دارد؛ تعداد خیلی زیاد آن نشانه‌ی اتصال‌های کوتاه و پرتعداد است."
                />
            </div>

            <div className="grid gap-5 md:gap-6 xl:grid-cols-2">
                <HistoryChart
                    {...common}
                    title="جدول conntrack"
                    specs={CONNTRACK}
                    kind="percent"
                    yMin={0}
                    yMax={100}
                    thresholds={[
                        { value: 80, label: 'هشدار ۸۰٪', tone: 'warning' },
                        { value: 95, label: 'بحرانی ۹۵٪', tone: 'critical' },
                    ]}
                    help="جدول ردیابی اتصال‌های فایروال. وقتی پر شود، اتصال‌های تازه بی‌صدا حذف می‌شوند؛ پس نزدیک ۱۰۰٪ شدنش خطرناک است."
                />
                <HistoryChart
                    {...common}
                    title="خطا و بسته‌های حذف‌شده"
                    specs={ERRORS}
                    kind="plain"
                    yMin={0}
                    unitLabel="در ثانیه"
                    help="خطاهای کارت شبکه و بسته‌هایی که صف پر یا فایروال رها کرده است. در حالت سالم نزدیک صفر می‌ماند."
                />
            </div>

            <SectionCard title="رابط‌های شبکه" subtitle={detail.static?.ifaces_default ? `رابط پیش‌فرض: ${detail.static.ifaces_default}` : undefined}>
                {ifaces.length === 0 ? (
                    <Empty>رابط پیش‌فرض هنوز گزارش نشده است.</Empty>
                ) : (
                    <Table>
                        <TableHeader>
                            <TableRow className="hover:bg-transparent">
                                {['رابط', 'وضعیت', 'سرعت', 'MTU', 'qdisc', 'tcp_cc'].map((h, i) => (
                                    <TableHead key={h} className={cn('pf-body whitespace-nowrap px-3 font-bold', i === 0 ? 'text-start' : 'text-end')}>{h}</TableHead>
                                ))}
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {ifaces.map((i) => (
                                <TableRow key={i.name}>
                                    <TableCell className="pf-body whitespace-nowrap px-3 text-start font-bold"><Num>{i.name}</Num></TableCell>
                                    <TableCell className="pf-body px-3 text-end">
                                        {i.up === null || i.up === undefined ? DASH : <Chip tone={i.up ? 'good' : 'bad'}>{i.up ? 'بالا' : 'پایین'}</Chip>}
                                    </TableCell>
                                    <TableCell className="pf-body whitespace-nowrap px-3 text-end"><Num>{i.speed_mbps ? `${fnum(i.speed_mbps)} Mbps` : DASH}</Num></TableCell>
                                    <TableCell className="pf-body px-3 text-end"><Num>{i.mtu ? fnum(i.mtu) : DASH}</Num></TableCell>
                                    <TableCell className="pf-body px-3 text-end"><Num>{i.qdisc ?? detail.static?.qdisc ?? DASH}</Num></TableCell>
                                    <TableCell className="pf-body px-3 text-end"><Num>{i.tcp_cc ?? detail.static?.tcp_cc ?? DASH}</Num></TableCell>
                                </TableRow>
                            ))}
                        </TableBody>
                    </Table>
                )}
                <Help>
                    وضعیت، سرعت و MTU هر رابط در داده‌ی فعلی عامل نیست و نمایش داده نمی‌شود. qdisc صف‌بندی بسته‌ها و tcp_cc الگوریتم کنترل ازدحام
                    است (مثلاً bbr). آخرین ارسال مجدد: {formatPercent(detail.latest?.tcp_retrans_pct, 1)}.
                </Help>
            </SectionCard>
        </div>
    )
}
