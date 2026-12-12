import type { CustomerChange, CustomerHealth } from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { cn } from '@/lib/utils'
import { Num } from '../profit/parts'
import { amountText, HEALTH_TONE, NO_DATA, pctText, signed } from './customerData'

export function HealthBadge({ health, label, className }: { health: CustomerHealth; label: string; className?: string }) {
    return (
        <Badge variant="outline" className={cn('whitespace-nowrap', HEALTH_TONE[health], className)}>
            {label}
        </Badge>
    )
}

/** A missing figure is a dash that says why, never a 0. */
export function NoData({ className }: { className?: string }) {
    return (
        <span title={NO_DATA} aria-label={NO_DATA} className={cn('cursor-help text-muted-foreground', className)}>
            —
        </span>
    )
}

const UP = 'text-[color:var(--pf-positive)]'
const DOWN = 'text-destructive'

function tone(change: CustomerChange): string {
    if (change.cls === 'up' || change.cls === 'strong_up' || change.cls === 'new') return UP
    if (change.cls === 'down' || change.cls === 'strong_down' || change.cls === 'severe_down') return DOWN
    if (change.state === 'no_pct' && change.abs) return change.abs > 0 ? UP : DOWN
    return 'text-muted-foreground'
}

/** A metric's change in one cell: the percentage on top, the absolute change under it. */
export function DeltaCell({
    change,
    unit,
    align = 'end',
}: {
    change: CustomerChange
    unit: 'toman' | 'gb' | 'count'
    align?: 'start' | 'end'
}) {
    if (change.state === 'insufficient' || change.abs === null) return <NoData />
    const absolute = (
        <Num className="pf-caption hidden text-muted-foreground sm:inline">
            {signed(change.abs, amountText(Math.abs(change.abs), unit))}
        </Num>
    )
    return (
        <div className={cn('flex flex-col leading-tight', align === 'end' ? 'items-end' : 'items-start')}>
            {change.state === 'ok' && change.pct !== null ? (
                <Num className={cn('font-bold', tone(change))}>{pctText(change.pct)}</Num>
            ) : change.state === 'new' ? (
                <span className={cn('font-bold', UP)}>جدید</span>
            ) : change.state === 'inactive' ? (
                <span className="text-muted-foreground" title="در هر دو ماه صفر است">
                    ۰
                </span>
            ) : (
                <span className={cn('font-bold', tone(change))} title="پایه‌ی مقایسه صفر یا منفی است؛ فقط تغییر مطلق معنا دارد">
                    {signed(change.abs, amountText(Math.abs(change.abs), unit))}
                </span>
            )}
            {change.state !== 'inactive' && change.state !== 'no_pct' && absolute}
        </div>
    )
}
