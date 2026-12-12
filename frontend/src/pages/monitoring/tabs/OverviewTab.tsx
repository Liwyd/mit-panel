import { useState } from 'react'
import { toast } from 'sonner'
import { BellOff, Check as CheckIcon, Lightbulb, Loader2 } from 'lucide-react'
import { monitoringAPI } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Num, SectionCard } from '../../profit/parts'
import {
    DASH,
    dateTime,
    fnum,
    formatBitsPerSec,
    formatBytes,
    formatDecimal,
    formatPercent,
} from '../format'
import { useAsync } from '../hooks'
import { kindLabel, SLOW_POLL_MS } from '../meta'
import { Chip, Empty, ErrorState, Fact, Meter, NativeSelect, percentTone, Rel, SeverityBadge } from '../parts'
import { RebootControl } from '../commands'
import { StatusChips } from '../StatusChips'
import { diskUsedPct, memUsedPct, type TabProps } from '../tabTypes'

function Tile({ label, value, sub, pct, warn, crit }: { label: string; value: React.ReactNode; sub?: React.ReactNode; pct?: number | null; warn?: number; crit?: number }) {
    return (
        <div className="min-w-0 rounded-lg border border-border p-3">
            <p className="pf-caption text-muted-foreground">{label}</p>
            <p className="mt-0.5 text-lg font-black leading-snug">{value}</p>
            {sub && <p className="pf-caption text-muted-foreground">{sub}</p>}
            {pct !== undefined && <Meter pct={pct} warn={warn} crit={crit} className="mt-1.5" />}
        </div>
    )
}

export function OverviewTab({ detail, onChanged }: TabProps) {
    const s = detail.latest
    const [acking, setAcking] = useState<number | null>(null)
    const [horizon, setHorizon] = useState<'24h' | '7d'>('24h')
    const active = detail.events.filter((e) => e.resolved_at === null)
    const insightsQ = useAsync(() => monitoringAPI.insights(detail.id, horizon), `insights:${detail.id}:${horizon}`, {
        intervalMs: SLOW_POLL_MS * 5,
        keepPrevious: true,
    })
    const insights = insightsQ.data?.insights ?? []

    const ack = (id: number) => {
        setAcking(id)
        monitoringAPI
            .ackEvent(id)
            .then(() => {
                toast.success('رویداد تأیید شد')
                onChanged()
            })
            .catch((error: unknown) => toast.error(error instanceof Error ? error.message : 'تأیید انجام نشد'))
            .finally(() => setAcking(null))
    }

    const [dismissing, setDismissing] = useState<number | null>(null)
    const dismiss = (id: number) => {
        setDismissing(id)
        monitoringAPI
            .dismissEvent(id)
            .then(() => {
                toast.success('هشدار رفع شد؛ تا عادی شدن وضعیت دوباره نمایش داده نمی‌شود')
                onChanged()
            })
            .catch((error: unknown) => toast.error(error instanceof Error ? error.message : 'رفع هشدار انجام نشد'))
            .finally(() => setDismissing(null))
    }

    const used = memUsedPct(s?.mem_total, s?.mem_avail)
    const disk = diskUsedPct(s?.disk_total, s?.disk_used)
    const cores = s?.cpu_cores ?? null
    const swapNone = s !== null && s.swap_total === 0

    return (
        <div className="space-y-5 md:space-y-6">
            <SectionCard title="وضعیت اجزا" subtitle="هر مورد جداگانه سنجیده می‌شود؛ نبودن داده یعنی «نامشخص»، نه «سالم»">
                <StatusChips detail={detail} />
            </SectionCard>

            <SectionCard title="اعداد کلیدی" subtitle={s?.ts ? <>آخرین نمونه: <Rel ts={s.ts} /></> : undefined}>
                {!s ? (
                    <Empty>هنوز نمونه‌ای از این سرور ثبت نشده است.</Empty>
                ) : (
                    <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                        <Tile
                            label="CPU"
                            value={<span className={percentTone(s.cpu, 80, 90)}><Num>{formatPercent(s.cpu)}</Num></span>}
                            sub={cores ? `${fnum(cores)} هسته` : undefined}
                            pct={s.cpu}
                        />
                        <Tile
                            label="Load (۱ / ۵ / ۱۵ دقیقه)"
                            value={<Num>{[s.load1, s.load5, s.load15].map((v) => formatDecimal(v, 2)).join(' / ')}</Num>}
                            sub={cores ? `نسبت به ${fnum(cores)} هسته` : undefined}
                        />
                        <Tile
                            label="RAM مصرفی"
                            value={<span className={percentTone(used, 90, 95)}><Num>{formatPercent(used)}</Num></span>}
                            sub={<><Num>{formatBytes(s.mem_avail)}</Num> در دسترس از <Num>{formatBytes(s.mem_total)}</Num></>}
                            pct={used}
                            warn={90}
                            crit={95}
                        />
                        <Tile
                            label="Swap"
                            value={swapNone ? 'ندارد' : <Num>{formatBytes(s.swap_used)}</Num>}
                            sub={swapNone ? 'swap روی این سرور فعال نیست' : s.swap_total ? <>از <Num>{formatBytes(s.swap_total)}</Num></> : undefined}
                        />
                        <Tile
                            label="دیسک"
                            value={<span className={percentTone(disk, 80, 90)}><Num>{formatPercent(disk)}</Num></span>}
                            sub={<><Num>{formatBytes(s.disk_avail)}</Num> آزاد</>}
                            pct={disk}
                        />
                        <Tile
                            label="شبکه (دریافت / ارسال)"
                            value={<span className="text-base"><Num>{formatBitsPerSec(s.net_rx_bps)}</Num> / <Num>{formatBitsPerSec(s.net_tx_bps)}</Num></span>}
                        />
                        <Tile
                            label="فشار PSI (CPU / حافظه / I/O)"
                            value={<Num>{[s.psi_cpu10, s.psi_mem10, s.psi_io10].map((v) => formatPercent(v, 1)).join(' / ')}</Num>}
                            sub="درصد زمان انتظار، میانگین ۱۰ ثانیه"
                        />
                        <Tile label="inode دیسک" value={<Num>{formatPercent(s.inode_pct, 1)}</Num>} pct={s.inode_pct} />
                        <Tile label="ارسال مجدد TCP" value={<Num>{formatPercent(s.tcp_retrans_pct, 1)}</Num>} />
                        <Tile label="conntrack" value={<Num>{formatPercent(s.conntrack_pct, 1)}</Num>} pct={s.conntrack_pct} warn={80} crit={95} />
                        <Tile
                            label="پردازه‌ها (در حال اجرا / مسدود)"
                            value={<Num>{fnum(s.procs_running ?? 0)} / {fnum(s.procs_blocked ?? 0)}</Num>}
                            sub={s.procs_running === null ? 'گزارش نشده' : undefined}
                        />
                        <Tile label="اتصال‌های برقرار (ESTABLISHED)" value={<Num>{s.tcp_estab === null ? DASH : fnum(s.tcp_estab)}</Num>} />
                    </div>
                )}
            </SectionCard>

            <div className="grid gap-5 md:gap-6 xl:grid-cols-2">
                <SectionCard
                    title="تحلیل‌ها"
                    subtitle="نتیجه‌گیری‌هایی که از داده‌های ثبت‌شده به دست آمده، همراه با شواهد"
                    action={
                        <NativeSelect label="بازه‌ی تحلیل" value={horizon} onChange={(v) => setHorizon(v === '7d' ? '7d' : '24h')} className="h-9">
                            <option value="24h">۲۴ ساعت اخیر</option>
                            <option value="7d">۷ روز اخیر</option>
                        </NativeSelect>
                    }
                >
                    {insightsQ.error && !insightsQ.data ? (
                        <ErrorState message={insightsQ.error} onRetry={insightsQ.reload} compact />
                    ) : insightsQ.loading ? (
                        <div className="h-24 animate-pulse rounded-lg bg-muted" aria-busy="true" />
                    ) : insights.length === 0 ? (
                        <Empty>در این بازه نکته‌ی قابل‌گزارشی دیده نمی‌شود.</Empty>
                    ) : (
                        <ul className={`space-y-4 ${insightsQ.stale ? 'opacity-60' : ''}`}>
                            {insights.map((insight, i) => (
                                <li key={`${insight.kind}-${i}`} className="space-y-1.5">
                                    <div className="flex flex-wrap items-center gap-2">
                                        <Lightbulb className="h-4 w-4 text-muted-foreground" />
                                        <SeverityBadge severity={insight.severity} />
                                        <span className="pf-body font-bold">{insight.title_fa}</span>
                                    </div>
                                    {insight.detail_fa && <p className="pf-caption ps-8 text-muted-foreground">{insight.detail_fa}</p>}
                                    {insight.evidence.length > 0 && (
                                        <ul className="pf-caption list-disc space-y-0.5 pe-0 ps-12 text-muted-foreground marker:text-muted-foreground/60">
                                            {insight.evidence.map((line, j) => (
                                                <li key={j}>
                                                    {line.label}: <Num className="font-bold text-foreground">{line.value}</Num>
                                                </li>
                                            ))}
                                        </ul>
                                    )}
                                    <p className="pf-caption ps-8 text-muted-foreground">
                                        بازه‌ی بررسی: {insight.window === '7d' ? '۷ روز اخیر' : '۲۴ ساعت اخیر'}
                                    </p>
                                </li>
                            ))}
                        </ul>
                    )}
                    {insightsQ.data && !insightsQ.data.insufficient && insightsQ.data.coverage < 0.9 && (
                        <p className="pf-caption mt-3 text-muted-foreground">
                            داده‌ی این بازه فقط {fnum(Math.round(insightsQ.data.coverage * 100))}٪ پوشش دارد؛ نتیجه‌ها با احتیاط خوانده شوند.
                        </p>
                    )}
                </SectionCard>

                <SectionCard title="هشدارهای فعال" subtitle={active.length ? `${fnum(active.length)} مورد` : undefined}>
                    {active.length === 0 ? (
                        <Empty>هشدار فعالی وجود ندارد.</Empty>
                    ) : (
                        <ul className="divide-y divide-border">
                            {active.map((event) => (
                                <li key={event.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 py-2.5">
                                    <div className="min-w-0 flex-1 space-y-0.5">
                                        <div className="flex flex-wrap items-center gap-2">
                                            <SeverityBadge severity={event.severity} />
                                            <span className="pf-body font-bold">{event.title}</span>
                                        </div>
                                        <p className="pf-caption text-muted-foreground">
                                            {kindLabel(event.kind)} · از {dateTime(event.started_at)}
                                        </p>
                                    </div>
                                    <Button size="sm" variant="outline" disabled={dismissing === event.id} onClick={() => dismiss(event.id)} className="gap-1.5" title="هشدار بسته می‌شود و تا وقتی وضعیت عادی نشود (حداکثر ۲۴ ساعت) دوباره نمایش داده نمی‌شود">
                                        {dismissing === event.id ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <BellOff className="h-3.5 w-3.5" />}
                                        رفع هشدار
                                    </Button>
                                    {event.acked_at ? (
                                        <Chip><CheckIcon className="h-3 w-3" />تأیید شد</Chip>
                                    ) : (
                                        <Button size="sm" variant="outline" disabled={acking === event.id} onClick={() => ack(event.id)} className="gap-1.5">
                                            {acking === event.id ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <CheckIcon className="h-3.5 w-3.5" />}
                                            تأیید
                                        </Button>
                                    )}
                                </li>
                            ))}
                        </ul>
                    )}
                </SectionCard>
            </div>

            <SectionCard title="عملیات" subtitle="فقط ری‌استارت دستی؛ هیچ اقدام خودکاری انجام نمی‌شود">
                <dl className="mb-4 grid grid-cols-2 gap-4 md:grid-cols-4">
                    <Fact label="نسخه‌ی عامل">{detail.agent_version ? <Num>{detail.agent_version}</Num> : DASH}</Fact>
                    <Fact label="آخرین ارتباط">{detail.last_seen_at ? <Rel ts={detail.last_seen_at} /> : DASH}</Fact>
                </dl>
                <RebootControl serverId={detail.id} serverName={detail.name} />
            </SectionCard>
        </div>
    )
}
