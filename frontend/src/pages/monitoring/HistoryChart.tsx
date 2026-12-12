import { useMemo, type ReactNode } from 'react'
import { TimeSeriesChart, type TsSeries, type TsThreshold } from '@/components/charts/TimeSeriesChart'
import type { MonEvent, MonRange } from '@/types'
import { Num, SectionCard } from '../profit/parts'
import { formatPercent } from './format'
import { useHistory } from './hooks'
import { ErrorState, Help, Insufficient } from './parts'
import { mapPoints, markersOf, pointsOf, statsOf, windowOf } from './series'
import type { UnitKind } from './format'

/** One line of a chart: a stored metric, optionally re-expressed in another unit. */
export interface SeriesSpec {
    metric: string
    label: string
    color: string
    /** Converts the stored value into the unit the chart draws. */
    map?: (value: number) => number
    /** The converted value falls as the stored one rises (the band flips). */
    invert?: boolean
    area?: boolean
    band?: boolean
    dashed?: boolean
}

export interface StatsSpec {
    /** The level «% of time at or above» counts against. */
    limit: number
    format: (value: number) => string
}

/** The fewest existing points that make peak / average / p95 worth showing. */
const MIN_POINTS = 5

/**
 * A card with one chart of one server's stored series: fetches its own history
 * (deduped with identical requests elsewhere), shows loading / error / empty
 * states, and optionally the peak, average, p95, time-over-limit and coverage.
 * `specs` must be a stable array (module constant or memoized).
 */
export function HistoryChart({
    title,
    subtitle,
    help,
    serverId,
    range,
    specs,
    kind,
    yMin,
    yMax,
    format,
    thresholds,
    events,
    markerKinds,
    unitLabel,
    height,
    stats,
    className,
    action,
    children,
}: {
    title: string
    subtitle?: ReactNode
    help?: ReactNode
    serverId: number
    range: MonRange
    specs: SeriesSpec[]
    kind: UnitKind
    yMin?: number
    yMax?: number
    format?: (value: number) => string
    thresholds?: TsThreshold[]
    events?: MonEvent[] | null
    markerKinds?: string[]
    unitLabel?: string
    height?: number
    stats?: StatsSpec
    className?: string
    action?: ReactNode
    children?: ReactNode
}) {
    const metrics = useMemo(() => [...new Set(specs.map((s) => s.metric))], [specs])
    const history = useHistory([serverId], metrics, range)
    const win = useMemo(() => windowOf(history.data), [history.data])
    const series = useMemo<TsSeries[]>(
        () =>
            specs.map((spec) => {
                const raw = pointsOf(history.data, serverId, spec.metric)
                return {
                    id: `${spec.metric}-${spec.label}`,
                    label: spec.label,
                    color: spec.color,
                    area: spec.area,
                    band: spec.band,
                    dashed: spec.dashed,
                    points: spec.map ? mapPoints(raw, spec.map, spec.invert) : raw,
                }
            }),
        [history.data, specs, serverId]
    )
    const markers = useMemo(() => markersOf(events, markerKinds), [events, markerKinds])
    const summary = useMemo(
        () => (stats && win && series[0] ? statsOf(series[0].points, win, stats.limit) : null),
        [stats, win, series]
    )

    return (
        <SectionCard title={title} subtitle={subtitle} className={className} action={action}>
            {history.error && !history.data ? (
                <ErrorState message={history.error} onRetry={history.reload} compact />
            ) : (
                <TimeSeriesChart
                    series={series}
                    from={win?.from ?? 0}
                    to={win?.to ?? 1}
                    resMs={win?.resMs ?? 0}
                    kind={kind}
                    format={format}
                    yMin={yMin}
                    yMax={yMax}
                    thresholds={thresholds}
                    markers={markers}
                    height={height}
                    unitLabel={unitLabel}
                    loading={history.loading || history.stale}
                    ariaLabel={`نمودار ${title}`}
                />
            )}
            {history.error && history.data && (
                <p className="pf-caption mt-2 text-destructive">به‌روزرسانی ناموفق بود؛ آخرین داده نمایش داده می‌شود.</p>
            )}
            {stats && summary && (
                <dl className="mt-4 grid grid-cols-2 gap-x-4 gap-y-3 border-t border-border pt-4 sm:grid-cols-5">
                    {summary.n < MIN_POINTS ? (
                        <div className="col-span-full">
                            <Insufficient />
                        </div>
                    ) : (
                        <>
                            <StatItem label="اوج (بیشترین)" hint="بیشترین مقدار ثبت‌شده در بازه">
                                {summary.peak !== null ? stats.format(summary.peak) : '—'}
                            </StatItem>
                            <StatItem label="میانگین">{summary.avg !== null ? stats.format(summary.avg) : '—'}</StatItem>
                            <StatItem label="صدک ۹۵" hint="در ۹۵٪ نمونه‌ها مقدار از این کمتر بوده است">
                                {summary.p95 !== null ? stats.format(summary.p95) : '—'}
                            </StatItem>
                            <StatItem
                                label={`زمان بالای ${stats.format(stats.limit)}`}
                                hint="سهم نمونه‌های ثبت‌شده که در این سطح یا بالاتر بوده‌اند؛ بازه‌های بدون داده شمرده نمی‌شوند"
                            >
                                {summary.shareAbove !== null ? formatPercent(summary.shareAbove * 100, 1) : '—'}
                            </StatItem>
                            <StatItem label="پوشش داده" hint="چه بخشی از بازه‌ی انتخاب‌شده اصلاً نمونه دارد">
                                {summary.coverage !== null ? formatPercent(summary.coverage * 100, 0) : '—'}
                            </StatItem>
                        </>
                    )}
                </dl>
            )}
            {children}
            {help && <Help>{help}</Help>}
        </SectionCard>
    )
}

function StatItem({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
    return (
        <div className="min-w-0">
            <dt className="pf-caption text-muted-foreground" title={hint}>
                {label}
            </dt>
            <dd className="mt-0.5 text-base font-bold leading-snug">
                <Num>{children}</Num>
            </dd>
        </div>
    )
}
