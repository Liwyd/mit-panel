import { useMemo } from 'react'
import { HardDrive } from 'lucide-react'
import { monitoringAPI } from '@/lib/api'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Num, SectionCard } from '../../profit/parts'
import { DASH, formatBytes, formatBytesPerSec, formatPercent } from '../format'
import { HistoryChart, type SeriesSpec } from '../HistoryChart'
import { useAsync } from '../hooks'
import { SLOW_POLL_MS } from '../meta'
import { Empty, Help, Meter, percentTone } from '../parts'
import { diskUsedPct, type TabProps } from '../tabTypes'
import type { MonMount } from '@/types'

const USED: SeriesSpec[] = [{ metric: 'disk_used_pct', label: 'دیسک مصرفی', color: 'var(--pf-s1)', area: true, band: true }]
const IO: SeriesSpec[] = [
    { metric: 'disk_read_bps', label: 'خواندن', color: 'var(--pf-s1)' },
    { metric: 'disk_write_bps', label: 'نوشتن', color: 'var(--pf-s2)' },
]
const PSI: SeriesSpec[] = [{ metric: 'psi_io10', label: 'فشار I/O (some)', color: 'var(--pf-s1)', area: true }]

const MARKERS = ['disk_full', 'disk_growth', 'reboot_detected']

export function DiskTab({ detail, range, events }: TabProps) {
    const s = detail.latest
    const total = s?.disk_total ?? null
    // Free space is not stored as a series: it follows from the used percentage and the disk size.
    const freeSpec = useMemo<SeriesSpec[]>(
        () =>
            total
                ? [
                      {
                          metric: 'disk_used_pct',
                          label: 'فضای آزاد',
                          color: 'var(--pf-s3)',
                          area: true,
                          invert: true,
                          map: (v: number) => Math.max(0, total * (1 - v / 100)),
                      },
                  ]
                : [],
        [total]
    )
    const growthQ = useAsync(() => monitoringAPI.insights(detail.id, '7d'), `insights:${detail.id}:7d`, {
        intervalMs: SLOW_POLL_MS * 5,
        keepPrevious: true,
    })
    const growth = (growthQ.data?.insights ?? []).find((i) => i.kind === 'disk_growth_eta')

    // The agent's per-mount list is not stored; the root volume's totals are.
    const mounts = useMemo<MonMount[]>(() => {
        if (!s || s.disk_total === null) return []
        return [{ path: 'دیسک اصلی', fs: null, total: s.disk_total, used: s.disk_used, avail: s.disk_avail }]
    }, [s])

    const common = { serverId: detail.id, range, events, markerKinds: MARKERS }

    return (
        <div className="space-y-5 md:space-y-6">
            <div className="grid gap-5 md:gap-6 xl:grid-cols-2">
                <HistoryChart
                    {...common}
                    title="درصد پر بودن دیسک"
                    subtitle={total ? `از ${formatBytes(total)}` : undefined}
                    specs={USED}
                    kind="percent"
                    yMin={0}
                    yMax={100}
                    format={(v) => formatPercent(v, 1)}
                    thresholds={[
                        { value: 80, label: 'هشدار ۸۰٪', tone: 'warning' },
                        { value: 90, label: 'بحرانی ۹۰٪', tone: 'critical' },
                    ]}
                />
                {freeSpec.length > 0 ? (
                    <HistoryChart
                        {...common}
                        title="فضای آزاد"
                        specs={freeSpec}
                        kind="bytes"
                        yMin={0}
                        yMax={total ?? undefined}
                        help="هشدار بحرانی با کمتر از ۲ گیگابایت فضای آزاد هم فعال می‌شود، حتی اگر درصد پایین باشد."
                    />
                ) : (
                    <div className="rounded-card border border-dashed border-border p-6 text-center text-muted-foreground">
                        ظرفیت دیسک هنوز گزارش نشده است.
                    </div>
                )}
            </div>

            <div className="grid gap-5 md:gap-6 xl:grid-cols-2">
                <HistoryChart
                    {...common}
                    title="سرعت خواندن و نوشتن"
                    specs={IO}
                    kind="bytes_ps"
                    yMin={0}
                    help="مجموع انتقال داده‌ی دیسک در ثانیه. نوشتن مداوم زیاد (لاگ‌ها، دیتابیس) هم دیسک را پر می‌کند و هم عمر SSD را کم می‌کند."
                />
                <HistoryChart
                    {...common}
                    title="فشار I/O (PSI)"
                    specs={PSI}
                    kind="percent"
                    yMin={0}
                    help="درصد زمانی که پردازه‌ها منتظر دیسک مانده‌اند؛ بالا بودنش یعنی دیسک گلوگاه است، حتی اگر CPU آرام باشد."
                />
            </div>

            <SectionCard title="رشد دیسک و پیش‌بینی پر شدن" subtitle="بر پایه‌ی روند ۷ روز اخیر؛ دست‌کم ۲۴ ساعت داده لازم است">
                {!growth ? (
                    <Empty>پیش‌بینی پر شدن دیسک ندارد: یا رشد قابل‌توجهی دیده نمی‌شود یا هنوز داده‌ی کافی نیست.</Empty>
                ) : (
                    <div className="space-y-2">
                        <p className="pf-body font-bold">{growth.title_fa}</p>
                        {growth.detail_fa && <p className="pf-caption text-muted-foreground">{growth.detail_fa}</p>}
                        <dl className="grid grid-cols-2 gap-4 sm:grid-cols-3">
                            {growth.evidence.map((line, i) => (
                                <div key={i}>
                                    <dt className="pf-caption text-muted-foreground">{line.label}</dt>
                                    <dd className="text-base font-bold"><Num>{line.value}</Num></dd>
                                </div>
                            ))}
                        </dl>
                    </div>
                )}
            </SectionCard>

            <SectionCard title="پارتیشن‌ها" subtitle={s?.inode_pct != null ? `inode: ${formatPercent(s.inode_pct, 1)} پر` : undefined}>
                {mounts.length === 0 ? (
                    <Empty>هنوز اطلاعات دیسک گزارش نشده است.</Empty>
                ) : (
                    <Table>
                        <TableHeader>
                            <TableRow className="hover:bg-transparent">
                                {['مسیر', 'کل', 'مصرفی', 'آزاد', 'پر بودن', 'inode'].map((h, i) => (
                                    <TableHead key={h} className={`pf-body whitespace-nowrap px-3 font-bold ${i < 1 ? 'text-start' : 'text-end'}`}>{h}</TableHead>
                                ))}
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {mounts.map((m) => {
                                const used = diskUsedPct(m.total, m.used)
                                return (
                                    <TableRow key={m.path}>
                                        <TableCell className="pf-body whitespace-nowrap px-3 text-start font-bold">
                                            <span className="inline-flex items-center gap-2"><HardDrive className="h-4 w-4 text-muted-foreground" />{m.path}</span>
                                        </TableCell>
                                        <TableCell className="pf-body whitespace-nowrap px-3 text-end"><Num>{formatBytes(m.total)}</Num></TableCell>
                                        <TableCell className="pf-body whitespace-nowrap px-3 text-end"><Num>{formatBytes(m.used)}</Num></TableCell>
                                        <TableCell className="pf-body whitespace-nowrap px-3 text-end"><Num>{formatBytes(m.avail)}</Num></TableCell>
                                        <TableCell className="pf-body min-w-[7rem] px-3 text-end">
                                            <span className={percentTone(used, 80, 90)}><Num>{formatPercent(used, 1)}</Num></span>
                                            <Meter pct={used} className="mt-1" />
                                        </TableCell>
                                        <TableCell className="pf-body whitespace-nowrap px-3 text-end">
                                            <span className={percentTone(s?.inode_pct ?? null, 80, 90)}>
                                                <Num>{s?.inode_pct != null ? formatPercent(s.inode_pct, 1) : DASH}</Num>
                                            </span>
                                        </TableCell>
                                    </TableRow>
                                )
                            })}
                        </TableBody>
                    </Table>
                )}
                <Help>
                    inode تعداد فایل‌هاست؛ حتی با فضای خالی، پر شدن inodeها جلوی ساخت فایل جدید را می‌گیرد. جدول فقط دیسک اصلی را نشان می‌دهد (فهرست تک‌تک
                    پارتیشن‌ها ذخیره نمی‌شود). سرعت لحظه‌ای: {formatBytesPerSec(s?.disk_read_bps)} خواندن، {formatBytesPerSec(s?.disk_write_bps)} نوشتن.
                </Help>
            </SectionCard>
        </div>
    )
}
