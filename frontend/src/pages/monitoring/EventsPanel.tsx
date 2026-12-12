import { useMemo, useState } from 'react'
import { toast } from 'sonner'
import { BellOff, Check as CheckIcon, Loader2 } from 'lucide-react'
import { monitoringAPI } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'
import type { MonEvent, MonSeverity } from '@/types'
import { Num, SectionCard } from '../profit/parts'
import { dateTime, fnum, formatDuration, toMs } from './format'
import { useAsync, useNow } from './hooks'
import { EVENT_KINDS, kindLabel, SLOW_POLL_MS } from './meta'
import { Chip, Empty, ErrorState, NativeSelect, Rel, SeverityBadge } from './parts'

type StatusFilter = 'active' | 'resolved' | 'all'

const PAGE = 20

/** A Tehran calendar day as the UTC instant its start (or end) falls on. */
function dayBoundary(day: string, end: boolean): string | null {
    if (!day) return null
    const at = new Date(`${day}T${end ? '23:59:59' : '00:00:00'}+03:30`)
    return Number.isNaN(at.getTime()) ? null : at.toISOString()
}

function detailLine(event: MonEvent): string | null {
    const d = event.detail
    if (typeof d === 'string') return d
    if (d && typeof d === 'object') {
        const message = (d as Record<string, unknown>).message
        if (typeof message === 'string') return message
    }
    return null
}

function EventRow({
    event,
    serverName,
    showServer,
    onAck,
    acking,
    onDismiss,
    dismissing,
    now,
}: {
    event: MonEvent
    serverName: string | null
    showServer: boolean
    onAck: (id: number) => void
    acking: boolean
    onDismiss: (id: number) => void
    dismissing: boolean
    now: number
}) {
    const active = event.resolved_at === null
    const started = toMs(event.started_at)
    const ended = toMs(event.resolved_at)
    const seconds = started === null ? null : ((ended ?? now) - started) / 1000
    const detail = detailLine(event)
    return (
        <li className={cn('flex flex-wrap items-start gap-x-4 gap-y-2 py-3', !active && 'opacity-75')}>
            <div className="min-w-0 flex-1 space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                    <SeverityBadge severity={event.severity} />
                    <span className="pf-body font-bold">{event.title}</span>
                    <Chip>{kindLabel(event.kind)}</Chip>
                </div>
                {detail && <p className="pf-caption text-muted-foreground">{detail}</p>}
                <p className="pf-caption flex flex-wrap gap-x-3 gap-y-0.5 text-muted-foreground">
                    {showServer && serverName && <span className="font-bold text-foreground">{serverName}</span>}
                    <span>
                        شروع: {dateTime(event.started_at)} (<Rel ts={event.started_at} />)
                    </span>
                    <span>
                        {active ? 'مدت تا الان' : 'مدت'}: {seconds !== null ? formatDuration(Math.max(seconds, 0)) : '—'}
                    </span>
                    {!active && event.resolved_at && <span>پایان: {dateTime(event.resolved_at)}</span>}
                </p>
            </div>
            <div className="flex items-center gap-2">
                <Chip tone={active ? 'warn' : 'good'}>{active ? 'فعال' : 'برطرف شد'}</Chip>
                {active && (
                    <Button size="sm" variant="outline" disabled={dismissing} onClick={() => onDismiss(event.id)} className="gap-1.5" title="هشدار بسته می‌شود و تا وقتی وضعیت عادی نشود (حداکثر ۲۴ ساعت) دوباره نمایش داده نمی‌شود">
                        {dismissing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <BellOff className="h-3.5 w-3.5" />}
                        رفع هشدار
                    </Button>
                )}
                {event.acked_at ? (
                    <Chip title={event.acked_by ? `توسط ${event.acked_by}` : undefined}>
                        <CheckIcon className="h-3 w-3" />
                        تأیید شد
                    </Chip>
                ) : (
                    active && (
                        <Button size="sm" variant="outline" disabled={acking} onClick={() => onAck(event.id)} className="gap-1.5">
                            {acking ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <CheckIcon className="h-3.5 w-3.5" />}
                            تأیید
                        </Button>
                    )
                )}
            </div>
        </li>
    )
}

/**
 * The incident list with its filters. On the server page `serverId` pins it to
 * that server and hides the server filter.
 */
export function EventsPanel({
    servers,
    serverId,
    title = 'رویدادها',
}: {
    servers: { id: number; name: string }[]
    serverId?: number
    title?: string
}) {
    const [server, setServer] = useState('')
    const [severity, setSeverity] = useState('')
    const [kind, setKind] = useState('')
    const [status, setStatus] = useState<StatusFilter>('all')
    const [fromDay, setFromDay] = useState('')
    const [toDay, setToDay] = useState('')
    const [shown, setShown] = useState(PAGE)
    const [acking, setAcking] = useState<number | null>(null)
    const [dismissing, setDismissing] = useState<number | null>(null)
    const now = useNow()

    const effectiveServer = serverId ?? (server ? Number(server) : null)
    const key = `${effectiveServer ?? ''}|${severity}|${kind}|${status}|${fromDay}|${toDay}`
    const events = useAsync(
        () =>
            monitoringAPI.events({
                server_id: effectiveServer,
                severity: (severity || null) as MonSeverity | null,
                kind: kind || null,
                status,
                from: dayBoundary(fromDay, false),
                to: dayBoundary(toDay, true),
                limit: 200,
            }),
        key,
        { intervalMs: SLOW_POLL_MS, keepPrevious: true }
    )

    const names = useMemo(() => new Map(servers.map((s) => [s.id, s.name])), [servers])
    const rows = useMemo(
        () =>
            [...(events.data ?? [])].sort((a, b) => {
                const activeA = a.resolved_at === null ? 0 : 1
                const activeB = b.resolved_at === null ? 0 : 1
                if (activeA !== activeB) return activeA - activeB
                return (toMs(b.started_at) ?? 0) - (toMs(a.started_at) ?? 0)
            }),
        [events.data]
    )

    const ack = (id: number) => {
        setAcking(id)
        monitoringAPI
            .ackEvent(id)
            .then(() => {
                toast.success('رویداد تأیید شد')
                events.reload()
            })
            .catch((error: unknown) => toast.error(error instanceof Error ? error.message : 'تأیید انجام نشد'))
            .finally(() => setAcking(null))
    }

    const dismiss = (id: number) => {
        setDismissing(id)
        monitoringAPI
            .dismissEvent(id)
            .then(() => {
                toast.success('هشدار رفع شد؛ تا عادی شدن وضعیت دوباره نمایش داده نمی‌شود')
                events.reload()
            })
            .catch((error: unknown) => toast.error(error instanceof Error ? error.message : 'رفع هشدار انجام نشد'))
            .finally(() => setDismissing(null))
    }

    const reset = () => {
        setShown(PAGE)
    }

    return (
        <SectionCard
            title={title}
            subtitle={events.data ? `${fnum(rows.length)} رویداد` : undefined}
            action={events.refreshing ? <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" /> : undefined}
        >
            <div className="mb-4 grid grid-cols-2 gap-2 md:grid-cols-3 xl:grid-cols-6">
                {serverId === undefined && (
                    <NativeSelect label="سرور" value={server} onChange={(v) => { setServer(v); reset() }}>
                        <option value="">همه‌ی سرورها</option>
                        <option value="0">نودهای مرزبان بدون سرور</option>
                        {servers.map((s) => (
                            <option key={s.id} value={s.id}>
                                {s.name}
                            </option>
                        ))}
                    </NativeSelect>
                )}
                <NativeSelect label="شدت" value={severity} onChange={(v) => { setSeverity(v); reset() }}>
                    <option value="">همه‌ی شدت‌ها</option>
                    <option value="critical">بحرانی</option>
                    <option value="warning">هشدار</option>
                    <option value="info">اطلاع</option>
                </NativeSelect>
                <NativeSelect label="نوع" value={kind} onChange={(v) => { setKind(v); reset() }}>
                    <option value="">همه‌ی انواع</option>
                    {EVENT_KINDS.map((k) => (
                        <option key={k} value={k}>
                            {kindLabel(k)}
                        </option>
                    ))}
                </NativeSelect>
                <NativeSelect label="وضعیت" value={status} onChange={(v) => { setStatus(v as StatusFilter); reset() }}>
                    <option value="all">فعال و برطرف‌شده</option>
                    <option value="active">فقط فعال</option>
                    <option value="resolved">فقط برطرف‌شده</option>
                </NativeSelect>
                <label className="flex items-center gap-2">
                    <span className="pf-caption shrink-0 text-muted-foreground">از</span>
                    <Input type="date" aria-label="از تاریخ" value={fromDay} onChange={(e) => { setFromDay(e.target.value); reset() }} dir="ltr" />
                </label>
                <label className="flex items-center gap-2">
                    <span className="pf-caption shrink-0 text-muted-foreground">تا</span>
                    <Input type="date" aria-label="تا تاریخ" value={toDay} onChange={(e) => { setToDay(e.target.value); reset() }} dir="ltr" />
                </label>
            </div>

            {events.loading ? (
                <div className="space-y-3" aria-busy="true" aria-label="در حال بارگذاری">
                    {Array.from({ length: 3 }, (_, i) => (
                        <div key={i} className="h-14 animate-pulse rounded-lg bg-muted" />
                    ))}
                </div>
            ) : events.error && !events.data ? (
                <ErrorState message={events.error} onRetry={events.reload} />
            ) : rows.length === 0 ? (
                <Empty>رویدادی با این فیلترها پیدا نشد.</Empty>
            ) : (
                <>
                    <ul className={cn('divide-y divide-border', events.stale && 'opacity-60')}>
                        {rows.slice(0, shown).map((event) => (
                            <EventRow
                                key={event.id}
                                event={event}
                                serverName={
                                    event.server_name ??
                                    (event.server_id === 0 ? 'نود مرزبان بدون سرور' : event.server_id !== null ? names.get(event.server_id) ?? null : null)
                                }
                                showServer={serverId === undefined}
                                onAck={ack}
                                acking={acking === event.id}
                                onDismiss={dismiss}
                                dismissing={dismissing === event.id}
                                now={now}
                            />
                        ))}
                    </ul>
                    {rows.length > shown && (
                        <div className="mt-3 flex justify-center">
                            <Button variant="ghost" size="sm" onClick={() => setShown((n) => n + PAGE)}>
                                نمایش بیشتر (<Num>{fnum(rows.length - shown)}</Num>)
                            </Button>
                        </div>
                    )}
                </>
            )}
            {events.error && events.data && (
                <p className="pf-caption mt-3 text-destructive">به‌روزرسانی ناموفق بود؛ آخرین فهرست نمایش داده می‌شود.</p>
            )}
        </SectionCard>
    )
}
