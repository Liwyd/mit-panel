import type { ReactNode } from 'react'
import { AlertTriangle, Clock, Loader2, RefreshCw, WifiOff } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import type { MonRange, MonServerStatus, MonSeverity } from '@/types'
import { Num } from '../profit/parts'
import { agoText, relativeTime } from './format'
import { useNow } from './hooks'
import { RANGES, SEVERITY_META, STATUS_META } from './meta'

/** A time that keeps counting: «۳ دقیقه پیش». */
export function Rel({ ts, className }: { ts: string | number | null | undefined; className?: string }) {
    const now = useNow()
    return <span className={className}>{relativeTime(ts, now)}</span>
}

/**
 * The status of a server. Four looks that cannot be mistaken for each other:
 * online is a solid pulsing green dot; stale is a hollow dashed amber ring (the
 * numbers are old, never "healthy"); offline is a solid red dot; connecting is
 * a grey ring that breathes.
 */
export function StatusDot({ status, className }: { status: MonServerStatus; className?: string }) {
    const label = STATUS_META[status].label
    return (
        <span role="img" aria-label={label} title={label} className={cn('relative flex h-3 w-3 shrink-0', className)}>
            {status === 'online' && (
                <>
                    <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-500 opacity-60" />
                    <span className="relative inline-flex h-3 w-3 rounded-full bg-emerald-500" />
                </>
            )}
            {status === 'stale' && (
                <span className="relative inline-flex h-3 w-3 rounded-full border-2 border-dashed border-amber-500 bg-transparent" />
            )}
            {status === 'offline' && <span className="relative inline-flex h-3 w-3 rounded-full bg-destructive" />}
            {status === 'connecting' && (
                <span className="relative inline-flex h-3 w-3 animate-pulse rounded-full border-2 border-muted-foreground/60" />
            )}
        </span>
    )
}

export function StatusLabel({ status, className }: { status: MonServerStatus; className?: string }) {
    const meta = STATUS_META[status]
    return <span className={cn('font-bold', meta.text, className)}>{meta.label}</span>
}

export function SeverityBadge({ severity, className }: { severity: MonSeverity; className?: string }) {
    const meta = SEVERITY_META[severity]
    return (
        <Badge variant="outline" className={cn('whitespace-nowrap', meta.badge, className)}>
            {meta.label}
        </Badge>
    )
}

type Tone = 'neutral' | 'good' | 'warn' | 'bad' | 'info'

const TONES: Record<Tone, string> = {
    neutral: 'border-border bg-transparent text-muted-foreground',
    good: 'border-transparent bg-emerald-500/15 text-emerald-700 dark:text-emerald-300',
    warn: 'border-transparent bg-amber-500/20 text-amber-700 dark:text-amber-300',
    bad: 'border-transparent bg-destructive/15 text-destructive',
    info: 'border-transparent bg-[color-mix(in_srgb,var(--pf-s1)_16%,transparent)] text-[color:var(--pf-s1)]',
}

export function Chip({ tone = 'neutral', children, title, className }: { tone?: Tone; children: ReactNode; title?: string; className?: string }) {
    return (
        <span
            title={title}
            className={cn(
                'inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 py-0.5 text-xs font-bold',
                TONES[tone],
                className
            )}
        >
            {children}
        </span>
    )
}

/** A coloured dot + label chip for the status row of a server. */
export function StateChip({ tone, label, state, title }: { tone: Tone; label: string; state: string; title?: string }) {
    const dot: Record<Tone, string> = {
        neutral: 'bg-muted-foreground/50',
        good: 'bg-emerald-500',
        warn: 'bg-amber-500',
        bad: 'bg-destructive',
        info: 'bg-[color:var(--pf-s1)]',
    }
    return (
        <span
            title={title}
            className="inline-flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-1.5 text-xs"
        >
            <i className={cn('inline-block h-2 w-2 rounded-full', dot[tone])} />
            <span className="text-muted-foreground">{label}</span>
            <span className="font-bold">{state}</span>
        </span>
    )
}

/** A notice strip: stale data, an offline server, a failed refresh. */
export function Banner({
    tone = 'warn',
    icon,
    children,
    action,
}: {
    tone?: 'warn' | 'bad' | 'info'
    icon?: ReactNode
    children: ReactNode
    action?: ReactNode
}) {
    const cls = {
        warn: 'border-amber-500/40 bg-amber-500/10 text-amber-800 dark:text-amber-200',
        bad: 'border-destructive/40 bg-destructive/10 text-destructive',
        info: 'border-border bg-muted/50 text-muted-foreground',
    }[tone]
    return (
        <div role="status" className={cn('pf-body flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border px-4 py-2.5', cls)}>
            {icon ?? <AlertTriangle className="h-4 w-4 shrink-0" />}
            <div className="min-w-0 flex-1">{children}</div>
            {action}
        </div>
    )
}

/** «آخرین داده N دقیقه پیش — این مقادیر زنده نیستند» for a stale or offline server. */
export function StaleBanner({
    status,
    lastSeen,
    minutes,
}: {
    status: MonServerStatus
    lastSeen: string | null
    minutes: number | null
}) {
    if (status === 'online') return null
    if (status === 'connecting') {
        return (
            <Banner tone="info" icon={<Loader2 className="h-4 w-4 shrink-0 animate-spin" />}>
                در انتظار اولین اتصال عامل. تا آن زمان هیچ داده‌ای برای این سرور ثبت نشده است.
            </Banner>
        )
    }
    if (!lastSeen || minutes === null) {
        return (
            <Banner tone="bad" icon={<WifiOff className="h-4 w-4 shrink-0" />}>
                از این سرور هنوز داده‌ای دریافت نشده است.
            </Banner>
        )
    }
    return (
        <Banner tone={status === 'offline' ? 'bad' : 'warn'} icon={status === 'offline' ? <WifiOff className="h-4 w-4 shrink-0" /> : <Clock className="h-4 w-4 shrink-0" />}>
            <span className="font-bold">آخرین داده {agoText(minutes)} — این مقادیر زنده نیستند</span>
            {status === 'offline' && <span> · سرور یا عامل پاسخ نمی‌دهد.</span>}
        </Banner>
    )
}

export function ErrorState({ message, onRetry, compact }: { message?: string | null; onRetry?: () => void; compact?: boolean }) {
    return (
        <div className={cn('flex flex-col items-center justify-center gap-3 text-center', compact ? 'py-6' : 'py-10')} role="alert">
            <p className="pf-body text-muted-foreground">{message || 'بارگذاری انجام نشد.'}</p>
            {onRetry && (
                <Button variant="outline" size="sm" onClick={onRetry} className="gap-2">
                    <RefreshCw className="h-3.5 w-3.5" />
                    تلاش دوباره
                </Button>
            )}
        </div>
    )
}

export function Empty({ children }: { children: ReactNode }) {
    return <p className="pf-body py-8 text-center text-muted-foreground">{children}</p>
}

/** A figure that cannot be trusted yet because too few samples exist. */
export function Insufficient({ className }: { className?: string }) {
    return (
        <span className={cn('text-muted-foreground', className)} title="نمونه‌ی کافی برای این بازه وجود ندارد">
            داده کافی نیست
        </span>
    )
}

export function Spinner({ className }: { className?: string }) {
    return <Loader2 className={cn('h-4 w-4 animate-spin', className)} />
}

/** A thin usage bar; the colour follows the thresholds passed in. */
export function Meter({
    pct,
    warn = 80,
    crit = 90,
    dim,
    className,
}: {
    pct: number | null
    warn?: number
    crit?: number
    dim?: boolean
    className?: string
}) {
    const value = pct === null ? 0 : Math.max(0, Math.min(100, pct))
    const color = pct === null ? 'bg-muted' : pct >= crit ? 'bg-destructive' : pct >= warn ? 'bg-amber-500' : 'bg-emerald-500'
    return (
        <div className={cn('h-1.5 w-full overflow-hidden rounded-full bg-muted', className)} aria-hidden>
            <div className={cn('h-full rounded-full transition-[width] duration-300', color, dim && 'opacity-40')} style={{ width: `${value}%` }} />
        </div>
    )
}

/** Text colour for a percentage against warning / critical limits. */
export function percentTone(value: number | null, warn: number, crit: number): string {
    if (value === null) return 'text-muted-foreground'
    if (value >= crit) return 'text-destructive'
    if (value >= warn) return 'text-amber-600 dark:text-amber-400'
    return ''
}

/** The segmented range control: زنده + the six stored windows. */
export function RangeControl({ value, onChange }: { value: MonRange; onChange: (range: MonRange) => void }) {
    return (
        <div role="group" aria-label="بازه‌ی زمانی" className="flex h-11 max-w-full overflow-x-auto rounded-lg border border-input bg-card p-1">
            {RANGES.map((r) => (
                <button
                    key={r.key}
                    type="button"
                    aria-pressed={value === r.key}
                    onClick={() => onChange(r.key)}
                    className={cn(
                        'pf-body flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md px-3 font-bold transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                        value === r.key ? 'bg-muted text-foreground' : 'text-muted-foreground hover:text-foreground'
                    )}
                >
                    {r.key === 'live' && (
                        <i className={cn('inline-block h-2 w-2 rounded-full', value === 'live' ? 'animate-pulse bg-emerald-500' : 'bg-muted-foreground/50')} />
                    )}
                    {r.label}
                </button>
            ))}
        </div>
    )
}

export interface TabDef<K extends string> {
    key: K
    label: string
    badge?: number
}

/** Tabs that scroll sideways on a phone instead of wrapping. */
export function Tabs<K extends string>({
    tabs,
    value,
    onChange,
    label = 'بخش‌ها',
}: {
    tabs: TabDef<K>[]
    value: K
    onChange: (key: K) => void
    label?: string
}) {
    return (
        <div role="tablist" aria-label={label} className="-mx-1 flex overflow-x-auto border-b border-border px-1">
            {tabs.map((tab) => (
                <button
                    key={tab.key}
                    id={`mon-tab-${tab.key}`}
                    type="button"
                    role="tab"
                    aria-selected={value === tab.key}
                    aria-controls={`mon-panel-${tab.key}`}
                    onClick={() => onChange(tab.key)}
                    className={cn(
                        'pf-body relative flex shrink-0 items-center gap-1.5 whitespace-nowrap px-4 py-2.5 font-bold transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring',
                        value === tab.key ? 'text-foreground' : 'text-muted-foreground hover:text-foreground'
                    )}
                >
                    {tab.label}
                    {tab.badge ? (
                        <span className="rounded-full bg-destructive px-1.5 text-[0.6875rem] leading-5 text-destructive-foreground">
                            <Num>{new Intl.NumberFormat('fa-IR').format(tab.badge)}</Num>
                        </span>
                    ) : null}
                    {value === tab.key && <span className="absolute inset-x-2 bottom-0 h-0.5 rounded-full bg-primary" />}
                </button>
            ))}
        </div>
    )
}

/** A labelled figure: the building block of the overview and system tabs. */
export function Fact({ label, children, hint, className }: { label: string; children: ReactNode; hint?: string; className?: string }) {
    return (
        <div className={cn('min-w-0', className)}>
            <dt className="pf-caption text-muted-foreground" title={hint}>
                {label}
            </dt>
            <dd className="mt-0.5 break-words text-base font-bold leading-snug">{children}</dd>
        </div>
    )
}

/** One or two sentences defining a metric, under the chart that shows it. */
export function Help({ children }: { children: ReactNode }) {
    return <p className="pf-caption mt-2 text-muted-foreground">{children}</p>
}

export function Check({
    checked,
    onChange,
    disabled,
    label,
    title,
}: {
    checked: boolean
    onChange: (checked: boolean) => void
    disabled?: boolean
    label: string
    title?: string
}) {
    return (
        <input
            type="checkbox"
            aria-label={label}
            title={title}
            checked={checked}
            disabled={disabled}
            onChange={(e) => onChange(e.target.checked)}
            className="h-4 w-4 shrink-0 cursor-pointer rounded border-input accent-[hsl(var(--primary))] disabled:cursor-not-allowed disabled:opacity-40"
        />
    )
}

/** A native select styled like the app's inputs (small, for filter rows). */
export function NativeSelect({
    value,
    onChange,
    children,
    label,
    className,
}: {
    value: string
    onChange: (value: string) => void
    children: ReactNode
    label: string
    className?: string
}) {
    return (
        <select
            aria-label={label}
            value={value}
            onChange={(e) => onChange(e.target.value)}
            className={cn(
                'pf-body h-11 rounded-lg border border-input bg-card px-3 shadow-sm focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2 focus:ring-offset-background',
                className
            )}
        >
            {children}
        </select>
    )
}
