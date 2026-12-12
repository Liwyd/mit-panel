import type { TsMarker, TsPoint } from '@/components/charts/TimeSeriesChart'
import type { MonEvent, MonHistory, MonHistoryPoint } from '@/types'
import { mean, percentile, toMs } from './format'
import { kindLabel } from './meta'

/** The window and resolution of one history answer, in milliseconds. */
export interface HistoryWindow {
    from: number
    to: number
    resMs: number
}

function toPoints(raw: MonHistoryPoint[]): TsPoint[] {
    const out: TsPoint[] = []
    for (const [ts, avg, min, max] of raw) {
        const t = toMs(ts)
        if (t === null) continue
        out.push({ t, v: avg ?? null, lo: min ?? null, hi: max ?? null })
    }
    return out.sort((a, b) => a.t - b.t)
}

/** Median distance between neighbouring points: the resolution when none is given. */
function medianStep(points: TsPoint[]): number {
    const steps: number[] = []
    for (let i = 1; i < points.length; i++) steps.push(points[i].t - points[i - 1].t)
    return percentile(steps, 50) ?? 0
}

export function windowOf(history: MonHistory | null): HistoryWindow | null {
    if (!history) return null
    let from = toMs(history.from)
    let to = toMs(history.to)
    let all: TsPoint[] = []
    for (const series of history.series ?? []) all = all.concat(toPoints(series.points ?? []))
    if (from === null || to === null || to <= from) {
        if (all.length === 0) return null
        from = Math.min(...all.map((p) => p.t))
        to = Math.max(...all.map((p) => p.t))
        if (to <= from) to = from + 60_000
    }
    const resMs = history.res > 0 ? history.res * 1000 : medianStep(toPoints(history.series?.[0]?.points ?? []))
    return { from, to, resMs }
}

/** The points of one server's metric (empty when the series is absent). */
export function pointsOf(history: MonHistory | null, serverId: number, metric: string): TsPoint[] {
    const found = history?.series?.find((s) => s.server_id === serverId && s.metric === metric)
    return found ? toPoints(found.points ?? []) : []
}

/**
 * Re-expresses a series in another unit. `invert` is for a quantity that falls
 * as the source rises (used % from available RAM): the band flips with it.
 */
export function mapPoints(points: TsPoint[], f: (value: number) => number, invert = false): TsPoint[] {
    return points.map((p) => {
        if (p.v === null) return { t: p.t, v: null }
        const lo = p.lo != null ? f(p.lo) : null
        const hi = p.hi != null ? f(p.hi) : null
        return { t: p.t, v: f(p.v), lo: invert ? hi : lo, hi: invert ? lo : hi }
    })
}

/** Pointwise sum of two series that share timestamps (a missing side leaves a gap). */
export function sumPoints(a: TsPoint[], b: TsPoint[]): TsPoint[] {
    const right = new Map(b.map((p) => [p.t, p]))
    return a.map((p) => {
        const other = right.get(p.t)
        if (p.v === null || !other || other.v === null) return { t: p.t, v: null }
        return { t: p.t, v: p.v + other.v, lo: null, hi: null }
    })
}

export interface SeriesStats {
    /** Points that exist: everything below is computed over these only. */
    n: number
    peak: number | null
    avg: number | null
    p95: number | null
    /** Share (0-1) of the existing points at or above `limit`. */
    shareAbove: number | null
    /** Share (0-1) of the window that has data. */
    coverage: number | null
}

/**
 * Peak comes from each bucket's max, the average and p95 from the bucket
 * averages. Missing buckets are not counted at all (not as zero, not as idle);
 * the coverage figure says how much of the window that leaves.
 */
export function statsOf(points: TsPoint[], window: HistoryWindow, limit: number): SeriesStats {
    const known = points.filter((p) => p.v !== null)
    const values = known.map((p) => p.v as number)
    const peaks = known.map((p) => p.hi ?? (p.v as number))
    const span = window.to - window.from
    return {
        n: known.length,
        peak: peaks.length ? Math.max(...peaks) : null,
        avg: mean(values),
        p95: percentile(values, 95),
        shareAbove: values.length ? values.filter((v) => v >= limit).length / values.length : null,
        coverage: window.resMs > 0 && span > 0 ? Math.min(1, (known.length * window.resMs) / span) : null,
    }
}

/** Newest point that has a value. */
export function lastValue(points: TsPoint[]): number | null {
    for (let i = points.length - 1; i >= 0; i--) if (points[i].v !== null) return points[i].v
    return null
}

/** Chart markers for a set of events; `kinds` limits which ones are drawn. */
export function markersOf(events: MonEvent[] | null | undefined, kinds?: string[]): TsMarker[] {
    const out: TsMarker[] = []
    for (const event of events ?? []) {
        if (kinds && !kinds.includes(event.kind)) continue
        const t = toMs(event.started_at)
        if (t === null) continue
        out.push({ t, label: `${kindLabel(event.kind)}: ${event.title}`, severity: event.severity })
    }
    return out
}

export const SERIES_COLORS = [
    'var(--pf-s1)',
    'var(--pf-s2)',
    'var(--pf-s3)',
    'var(--mon-c4)',
    'var(--mon-c5)',
    'var(--mon-c6)',
    'var(--mon-c7)',
    'var(--mon-c8)',
]
