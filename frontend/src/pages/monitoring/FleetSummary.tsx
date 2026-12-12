import { Card } from '@/components/ui/card'
import { cn } from '@/lib/utils'
import type { MonFleet, MonFleetServer } from '@/types'
import { Num } from '../profit/parts'
import { fnum } from './format'

export type FleetFilter = 'all' | 'online' | 'offline' | 'warning' | 'critical' | 'no_data'

export function matchesFilter(server: MonFleetServer, filter: FleetFilter): boolean {
    switch (filter) {
        case 'online':
            return server.status === 'online'
        case 'offline':
            return server.status === 'offline'
        case 'warning':
            return server.severity === 'warning'
        case 'critical':
            return server.severity === 'critical'
        case 'no_data':
            return server.latest === null || server.status === 'connecting'
        default:
            return true
    }
}

interface TileDef {
    key: keyof MonFleet['summary']
    label: string
    /** Clicking the tile filters the cards and the table to it. */
    filter?: FleetFilter
    tone?: 'good' | 'bad' | 'warn'
    hint?: string
}

const TILES: TileDef[] = [
    { key: 'total', label: 'کل سرورها', filter: 'all' },
    { key: 'online', label: 'آنلاین', filter: 'online', tone: 'good' },
    { key: 'offline', label: 'آفلاین', filter: 'offline', tone: 'bad' },
    { key: 'warning', label: 'در وضعیت هشدار', filter: 'warning', tone: 'warn' },
    { key: 'critical', label: 'در وضعیت بحرانی', filter: 'critical', tone: 'bad' },
    { key: 'no_data', label: 'بدون داده', filter: 'no_data' },
    { key: 'alerts', label: 'هشدارهای فعال', tone: 'warn' },
    { key: 'oom_24h', label: 'OOM در ۲۴ ساعت', tone: 'bad', hint: 'تعداد killهای حافظه (OOM) در ۲۴ ساعت گذشته' },
    { key: 'unhealthy_services', label: 'سرویس ناسالم', tone: 'bad' },
    { key: 'certs_expiring', label: 'گواهی نزدیک انقضا', tone: 'warn', hint: 'گواهی‌هایی که کمتر از ۱۴ روز به انقضایشان مانده (بدون گواهی‌های نادیده‌گرفته‌شده)' },
]

const TONE: Record<NonNullable<TileDef['tone']>, string> = {
    good: 'text-emerald-600 dark:text-emerald-400',
    bad: 'text-destructive',
    warn: 'text-amber-600 dark:text-amber-400',
}

export function FleetSummary({
    summary,
    filter,
    onFilter,
}: {
    summary: MonFleet['summary']
    filter: FleetFilter
    onFilter: (filter: FleetFilter) => void
}) {
    return (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 sm:gap-4 lg:grid-cols-5">
            {TILES.map((tile) => {
                const value = summary[tile.key] ?? 0
                const active = tile.filter !== undefined && tile.filter !== 'all' && filter === tile.filter
                const body = (
                    <Card
                        className={cn(
                            'h-full min-w-0 p-4 transition-colors sm:p-5',
                            tile.filter && 'hover:bg-muted/40',
                            active && 'ring-2 ring-ring'
                        )}
                        title={tile.hint}
                    >
                        <p className="pf-caption text-muted-foreground">{tile.label}</p>
                        <p className={cn('mt-1 text-[1.375rem] font-black leading-snug', value > 0 && tile.tone && TONE[tile.tone])}>
                            <Num>{fnum(value)}</Num>
                        </p>
                    </Card>
                )
                if (!tile.filter) return <div key={tile.key}>{body}</div>
                const target = tile.filter
                return (
                    <button
                        key={tile.key}
                        type="button"
                        aria-pressed={active}
                        onClick={() => onFilter(active || target === 'all' ? 'all' : target)}
                        className="text-start focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background rounded-card"
                    >
                        {body}
                    </button>
                )
            })}
        </div>
    )
}
