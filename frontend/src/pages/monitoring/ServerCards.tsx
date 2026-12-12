import { memo } from 'react'
import { ArrowDown, ArrowUp, Clock, Cpu, HardDrive, MemoryStick, ShieldAlert } from 'lucide-react'
import { Card } from '@/components/ui/card'
import { Sparkline } from '@/components/charts/Sparkline'
import type { TsPoint } from '@/components/charts/TimeSeriesChart'
import { cn } from '@/lib/utils'
import type { MonFleetServer } from '@/types'
import { Num } from '../profit/parts'
import { certTone, daysText } from './certs'
import {
    agoText,
    DASH,
    fnum,
    formatBitsPerSec,
    formatBytes,
    formatPercent,
    minutesSince,
} from './format'
import { useNow } from './hooks'
import { kindLabel, SEVERITY_META } from './meta'
import { Chip, Meter, percentTone, Rel, SeverityBadge, StaleBanner, StatusDot, StatusLabel } from './parts'

function Metric({
    icon,
    label,
    value,
    sub,
    pct,
    warn,
    crit,
    dim,
    tone,
}: {
    icon: React.ReactNode
    label: string
    value: React.ReactNode
    sub?: React.ReactNode
    pct?: number | null
    warn?: number
    crit?: number
    dim: boolean
    tone?: string
}) {
    return (
        <div className="min-w-0">
            <div className="pf-caption flex items-center gap-1.5 text-muted-foreground">
                {icon}
                {label}
            </div>
            <div className={cn('mt-0.5 flex items-baseline gap-2', dim && 'opacity-60')}>
                <span className={cn('text-base font-black leading-snug', tone)}>{value}</span>
                {sub && <span className="pf-caption truncate text-muted-foreground">{sub}</span>}
            </div>
            {pct !== undefined && <Meter pct={pct} warn={warn} crit={crit} dim={dim} className="mt-1" />}
        </div>
    )
}

export interface CardSpark {
    points: TsPoint[]
    from: number
    to: number
    resMs: number
}

export const ServerCard = memo(function ServerCard({
    server,
    spark,
    onOpen,
}: {
    server: MonFleetServer
    spark: CardSpark | null
    onOpen: (id: number) => void
}) {
    const now = useNow()
    const { latest, status } = server
    const live = status === 'online'
    const dim = !live
    const minutes = minutesSince(server.last_seen_at, now)
    const alertsShown = server.alerts.slice(0, 2)
    const alertsMore = server.alerts.length - alertsShown.length
    const place = [server.role, server.location].filter(Boolean).join(' · ')

    return (
        <button
            type="button"
            onClick={() => onOpen(server.id)}
            className="block w-full text-start focus-visible:outline-none"
            aria-label={`${server.name}: ${STATUS_TEXT[status]}`}
        >
            <Card
                className={cn(
                    'h-full min-w-0 space-y-4 p-4 transition-colors hover:bg-muted/30 sm:p-5',
                    status === 'stale' && 'border-dashed border-amber-500/70',
                    status === 'offline' && 'border-destructive/50',
                    'focus-visible:ring-2 focus-visible:ring-ring'
                )}
            >
                <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                        <div className="flex items-center gap-2.5">
                            <StatusDot status={status} />
                            <h3 className="truncate text-base font-black leading-snug">{server.name}</h3>
                        </div>
                        <p className="pf-caption mt-0.5 truncate text-muted-foreground">
                            {place || 'نقش و موقعیت تعیین نشده'}
                        </p>
                    </div>
                    {server.severity && <SeverityBadge severity={server.severity} />}
                </div>

                <p className="pf-caption flex flex-wrap items-center gap-x-2 gap-y-0.5 text-muted-foreground">
                    <StatusLabel status={status} />
                    <span aria-hidden>·</span>
                    <span className="flex items-center gap-1">
                        <Clock className="h-3 w-3" />
                        {server.last_seen_at ? (
                            <>
                                آخرین ارتباط <Rel ts={server.last_seen_at} />
                            </>
                        ) : (
                            'هنوز ارتباطی نبوده'
                        )}
                    </span>
                    {server.agent_version && (
                        <>
                            <span aria-hidden>·</span>
                            <Num>v{server.agent_version}</Num>
                        </>
                    )}
                </p>

                {(status === 'stale' || status === 'offline') && latest && minutes !== null && (
                    <p className={cn('pf-caption font-bold', status === 'offline' ? 'text-destructive' : 'text-amber-700 dark:text-amber-300')}>
                        آخرین داده {agoText(minutes)} — این مقادیر زنده نیستند
                    </p>
                )}

                {status === 'connecting' ? (
                    <StaleBanner status="connecting" lastSeen={null} minutes={null} />
                ) : !latest ? (
                    <p className="pf-body py-4 text-center text-muted-foreground">داده‌ای ثبت نشده</p>
                ) : (
                    <>
                        <div className="grid grid-cols-2 gap-x-5 gap-y-3.5">
                            <div className="col-span-2 flex items-end justify-between gap-3">
                                <Metric
                                    icon={<Cpu className="h-3 w-3" />}
                                    label="CPU"
                                    value={<Num>{formatPercent(latest.cpu)}</Num>}
                                    sub={latest.cores ? `${fnum(latest.cores)} هسته` : undefined}
                                    pct={latest.cpu}
                                    dim={dim}
                                    tone={percentTone(latest.cpu, 80, 90)}
                                />
                                {spark && (
                                    <Sparkline
                                        points={spark.points}
                                        from={spark.from}
                                        to={spark.to}
                                        resMs={spark.resMs}
                                        min={0}
                                        max={100}
                                        width={104}
                                        height={30}
                                        className={cn(dim && 'opacity-50')}
                                    />
                                )}
                            </div>
                            <Metric
                                icon={<MemoryStick className="h-3 w-3" />}
                                label="RAM مصرفی"
                                value={<Num>{formatPercent(latest.mem_used_pct)}</Num>}
                                sub={
                                    latest.mem_avail !== null ? (
                                        <>
                                            <Num>{formatBytes(latest.mem_avail)}</Num> آزاد
                                        </>
                                    ) : undefined
                                }
                                pct={latest.mem_used_pct}
                                warn={90}
                                crit={95}
                                dim={dim}
                                tone={percentTone(latest.mem_used_pct, 90, 95)}
                            />
                            <Metric
                                icon={<HardDrive className="h-3 w-3" />}
                                label="دیسک"
                                value={<Num>{formatPercent(latest.disk_pct)}</Num>}
                                pct={latest.disk_pct}
                                dim={dim}
                                tone={percentTone(latest.disk_pct, 80, 90)}
                            />
                            <div className={cn('min-w-0', dim && 'opacity-60')}>
                                <div className="pf-caption text-muted-foreground">Swap</div>
                                <div className="mt-0.5 text-sm font-bold">
                                    {latest.swap_used === null ? DASH : <Num>{formatBytes(latest.swap_used)}</Num>}
                                </div>
                            </div>
                            <div className={cn('min-w-0', dim && 'opacity-60')}>
                                <div className="pf-caption text-muted-foreground">فشار CPU (PSI)</div>
                                <div className="mt-0.5 text-sm font-bold">
                                    <Num>{formatPercent(latest.psi_cpu10)}</Num>
                                </div>
                            </div>
                            <div className={cn('col-span-2 flex flex-wrap items-center gap-x-5 gap-y-1', dim && 'opacity-60')}>
                                <span className="flex items-center gap-1.5 text-sm font-bold">
                                    <ArrowDown className="h-3.5 w-3.5 text-[color:var(--pf-s1)]" aria-label="دریافت" />
                                    <Num>{formatBitsPerSec(latest.net_rx_bps)}</Num>
                                </span>
                                <span className="flex items-center gap-1.5 text-sm font-bold">
                                    <ArrowUp className="h-3.5 w-3.5 text-[color:var(--pf-s2)]" aria-label="ارسال" />
                                    <Num>{formatBitsPerSec(latest.net_tx_bps)}</Num>
                                </span>
                            </div>
                        </div>
                    </>
                )}

                {(server.services_bad > 0 || server.certs_min_days !== null || server.alerts.length > 0) && (
                    <div className="flex flex-wrap gap-1.5 border-t border-border pt-3">
                        {server.services_bad > 0 && (
                            <Chip tone="bad">
                                <ShieldAlert className="h-3 w-3" />
                                <Num>{fnum(server.services_bad)}</Num> سرویس ناسالم
                            </Chip>
                        )}
                        {server.certs_min_days !== null && (
                            <Chip tone={certTone(server.certs_min_days)} title="نزدیک‌ترین انقضای گواهی">
                                گواهی: {daysText(server.certs_min_days)}
                            </Chip>
                        )}
                        {alertsShown.map((alert, i) => (
                            <Chip
                                key={`${alert.kind}-${i}`}
                                tone={alert.severity === 'critical' ? 'bad' : alert.severity === 'warning' ? 'warn' : 'info'}
                                title={`${SEVERITY_META[alert.severity].label}: ${alert.title}`}
                            >
                                {kindLabel(alert.kind)}
                            </Chip>
                        ))}
                        {alertsMore > 0 && (
                            <Chip>
                                +<Num>{fnum(alertsMore)}</Num>
                            </Chip>
                        )}
                    </div>
                )}
            </Card>
        </button>
    )
})

const STATUS_TEXT = { online: 'آنلاین', stale: 'داده‌ی قدیمی', offline: 'آفلاین', connecting: 'در حال اتصال' } as const

export function ServerCards({
    servers,
    sparks,
    onOpen,
}: {
    servers: MonFleetServer[]
    sparks: Map<number, CardSpark>
    onOpen: (id: number) => void
}) {
    return (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {servers.map((server) => (
                <ServerCard key={server.id} server={server} spark={sparks.get(server.id) ?? null} onOpen={onOpen} />
            ))}
        </div>
    )
}
