/**
 * Hand-written SVG time-series chart: several line/area series on one axis,
 * an optional min-max band, threshold lines, gaps where data is missing, event
 * markers and a hover crosshair with a tooltip.
 *
 * Honesty rules, because this draws infrastructure health:
 *  - a missing sample is a gap, never a line to zero and never interpolated:
 *    two neighbouring points further apart than 2.5x the resolution are not
 *    joined;
 *  - an empty window says so instead of drawing an empty axis;
 *  - when the data covers only part of the window, a note says how much.
 *
 * Time runs left to right (oldest on the left) like the other charts of the
 * app, so the SVG is `dir="ltr"` inside the RTL page. Colours come from the
 * `--pf-*` / `--mon-*` CSS variables, so both themes work.
 */

import { useMemo, useRef, useState } from 'react'
import { cn } from '@/lib/utils'
import { MAX_POINTS } from '@/pages/monitoring/meta'
import {
    dateTime,
    niceScale,
    tickLabel,
    timeTickLabel,
    timeTicks,
    valueFormatter,
    fnum,
    type UnitKind,
} from '@/pages/monitoring/format'
import { useElementWidth } from '@/pages/profit/useElementWidth'
import { TipRow, TipTitle, useChartTip } from '@/pages/profit/useChartTip'
import type { MonSeverity } from '@/types'

export interface TsPoint {
    /** Epoch milliseconds. */
    t: number
    /** The value (the average for a rolled-up point); null = no sample. */
    v: number | null
    /** Lowest and highest value inside the point's bucket, for the band. */
    lo?: number | null
    hi?: number | null
}

export interface TsSeries {
    id: string
    label: string
    color: string
    points: TsPoint[]
    area?: boolean
    band?: boolean
    dashed?: boolean
}

export interface TsThreshold {
    value: number
    label?: string
    tone?: 'warning' | 'critical' | 'neutral'
}

export interface TsMarker {
    t: number
    label: string
    severity: MonSeverity
}

export interface TimeSeriesChartProps {
    series: TsSeries[]
    /** The window drawn, epoch milliseconds. */
    from: number
    to: number
    /** Seconds between points, in ms. Gaps larger than 2.5x are not joined. */
    resMs: number
    kind: UnitKind
    /** Tooltip value formatter; defaults to the one of `kind`. */
    format?: (value: number) => string
    yMin?: number
    yMax?: number
    thresholds?: TsThreshold[]
    markers?: TsMarker[]
    height?: number
    /** A request is in flight: with data it dims, without it a skeleton shows. */
    loading?: boolean
    ariaLabel: string
    /** The unit named once for the axis, top end of the legend row. */
    unitLabel?: string
    className?: string
}

const GAP_FACTOR = 2.5
const PAD_TOP = 12
const PAD_RIGHT = 14
const PAD_BOTTOM = 26
const THRESHOLD_COLOR: Record<NonNullable<TsThreshold['tone']>, string> = {
    warning: '#d97706',
    critical: '#dc2626',
    neutral: 'hsl(var(--muted-foreground))',
}
const MARKER_COLOR: Record<MonSeverity, string> = { info: '#2a78d6', warning: '#d97706', critical: '#dc2626' }

/** Never more than MAX_POINTS per series: buckets are averaged, band kept. */
function decimate(points: TsPoint[], max: number): TsPoint[] {
    if (points.length <= max) return points
    const size = Math.ceil(points.length / max)
    const out: TsPoint[] = []
    for (let i = 0; i < points.length; i += size) {
        const chunk = points.slice(i, i + size)
        const t = chunk[Math.floor(chunk.length / 2)].t
        const known = chunk.filter((p) => p.v !== null)
        if (known.length === 0) {
            out.push({ t, v: null })
            continue
        }
        let sum = 0
        let lo = Infinity
        let hi = -Infinity
        for (const p of known) {
            sum += p.v as number
            lo = Math.min(lo, p.lo ?? (p.v as number))
            hi = Math.max(hi, p.hi ?? (p.v as number))
        }
        out.push({ t, v: sum / known.length, lo, hi })
    }
    return out
}

type Segment = TsPoint[]

/** Consecutive points with a value, split wherever data is missing. */
function segmentsOf(points: TsPoint[], resMs: number, from: number, to: number): Segment[] {
    const limit = resMs > 0 ? resMs * GAP_FACTOR : Infinity
    const segments: Segment[] = []
    let current: Segment = []
    let previous: TsPoint | null = null
    for (const point of points) {
        if (point.v === null || !Number.isFinite(point.v) || point.t < from - resMs || point.t > to + resMs) {
            if (current.length) segments.push(current)
            current = []
            previous = null
            continue
        }
        if (previous && point.t - previous.t > limit) {
            segments.push(current)
            current = []
        }
        current.push(point)
        previous = point
    }
    if (current.length) segments.push(current)
    return segments
}

function nearestIndex(points: TsPoint[], t: number): number {
    let lo = 0
    let hi = points.length - 1
    while (hi - lo > 1) {
        const mid = (lo + hi) >> 1
        if (points[mid].t < t) lo = mid
        else hi = mid
    }
    return Math.abs(points[lo].t - t) <= Math.abs(points[hi].t - t) ? lo : hi
}

const r1 = (n: number) => Math.round(n * 10) / 10

export function TimeSeriesChart({
    series,
    from,
    to,
    resMs,
    kind,
    format,
    yMin,
    yMax,
    thresholds = [],
    markers = [],
    height = 240,
    loading = false,
    ariaLabel,
    unitLabel,
    className,
}: TimeSeriesChartProps) {
    const wrapRef = useRef<HTMLDivElement>(null)
    const width = useElementWidth(wrapRef, 640)
    const { containerRef, bind, element } = useChartTip()
    const [hoverX, setHoverX] = useState<number | null>(null)
    const fmt = format ?? valueFormatter(kind)

    const padLeft = kind === 'bytes' || kind === 'bytes_ps' ? 64 : 42
    const pad = { top: PAD_TOP, right: PAD_RIGHT, bottom: PAD_BOTTOM, left: padLeft }
    const plotW = Math.max(40, width - padLeft - PAD_RIGHT)
    const plotH = height - PAD_TOP - PAD_BOTTOM
    const span = Math.max(1, to - from)

    const prepared = useMemo(
        () => series.map((s) => ({ ...s, points: decimate(s.points, MAX_POINTS) })),
        [series]
    )

    // The share of the window that has data: the best series, points x resolution.
    const coverage = useMemo(() => {
        if (resMs <= 0) return null
        let best = 0
        for (const s of series) {
            const n = s.points.filter((p) => p.v !== null).length
            best = Math.max(best, n)
        }
        return Math.min(1, (best * resMs) / span)
    }, [series, resMs, span])

    const scale = useMemo(() => {
        let lo = Infinity
        let hi = -Infinity
        for (const s of prepared) {
            for (const p of s.points) {
                if (p.v === null) continue
                lo = Math.min(lo, p.v, p.lo ?? p.v)
                hi = Math.max(hi, p.v, p.hi ?? p.v)
            }
        }
        if (!Number.isFinite(lo)) return null
        const low = yMin ?? Math.min(0, lo)
        const high = yMax ?? hi
        const nice = niceScale(low, high, kind, kind === 'percent' ? 5 : 4)
        const min = yMin ?? nice.min
        const max = yMax ?? nice.max
        return { min, max, ticks: nice.ticks.filter((t) => t >= min - 1e-9 && t <= max + 1e-9) }
    }, [prepared, yMin, yMax, kind])

    const xOf = (t: number) => pad.left + ((t - from) / span) * plotW
    const yOf = (v: number) => {
        if (!scale) return 0
        const ratio = (v - scale.min) / (scale.max - scale.min || 1)
        return pad.top + (1 - Math.min(1.02, Math.max(-0.02, ratio))) * plotH
    }

    // The heavy layer: lines, areas and bands. Rebuilt only when data or size changes.
    const layer = useMemo(() => {
        if (!scale) return null
        const x = (t: number) => padLeft + ((t - from) / span) * plotW
        const y = (v: number) => {
            const ratio = (v - scale.min) / (scale.max - scale.min || 1)
            return PAD_TOP + (1 - Math.min(1.02, Math.max(-0.02, ratio))) * plotH
        }
        const base = y(Math.max(scale.min, Math.min(0, scale.max)))
        return prepared.map((s) => {
            const segments = segmentsOf(s.points, resMs, from, to)
            let line = ''
            let area = ''
            let band = ''
            const dots: { x: number; y: number }[] = []
            for (const seg of segments) {
                if (seg.length === 1) {
                    dots.push({ x: x(seg[0].t), y: y(seg[0].v as number) })
                    continue
                }
                const coords = seg.map((p) => `${r1(x(p.t))},${r1(y(p.v as number))}`)
                line += `M${coords.join('L')}`
                if (s.area) {
                    area += `M${r1(x(seg[0].t))},${r1(base)}L${coords.join('L')}L${r1(x(seg[seg.length - 1].t))},${r1(base)}Z`
                }
                if (s.band && seg.every((p) => p.lo != null && p.hi != null)) {
                    const upper = seg.map((p) => `${r1(x(p.t))},${r1(y(p.hi as number))}`)
                    const lower = seg
                        .map((p) => `${r1(x(p.t))},${r1(y(p.lo as number))}`)
                        .reverse()
                    band += `M${upper.join('L')}L${lower.join('L')}Z`
                }
            }
            return (
                <g key={s.id}>
                    {band && <path d={band} fill={s.color} opacity={0.16} />}
                    {area && <path d={area} fill={s.color} opacity={0.12} />}
                    {line && (
                        <path
                            d={line}
                            fill="none"
                            stroke={s.color}
                            strokeWidth={1.75}
                            strokeLinejoin="round"
                            strokeLinecap="round"
                            strokeDasharray={s.dashed ? '5 4' : undefined}
                        />
                    )}
                    {dots.map((d, i) => (
                        <circle key={i} cx={d.x} cy={d.y} r={2.5} fill={s.color} />
                    ))}
                </g>
            )
        })
    }, [prepared, scale, from, to, span, resMs, padLeft, plotW, plotH])

    const xTicks = useMemo(
        () => timeTicks(from, to, Math.max(3, Math.min(8, Math.floor(plotW / 90)))),
        [from, to, plotW]
    )

    const hasData = scale !== null
    const hasPoints = prepared.some((s) => s.points.length > 0)

    if (!hasData) {
        return (
            <div
                className={cn(
                    'flex items-center justify-center rounded-lg border border-dashed border-border text-center',
                    className
                )}
                style={{ height }}
                role="img"
                aria-label={ariaLabel}
            >
                {loading && !hasPoints ? (
                    <div className="h-full w-full animate-pulse rounded-lg bg-muted/60" aria-busy="true" />
                ) : (
                    <p className="pf-body px-4 text-muted-foreground">داده‌ای برای این بازه ثبت نشده</p>
                )}
            </div>
        )
    }

    const onMove = (event: React.PointerEvent<SVGSVGElement>) => {
        const box = event.currentTarget.getBoundingClientRect()
        const px = event.clientX - box.left
        const t = from + ((px - pad.left) / plotW) * span
        if (t < from - span * 0.01 || t > to + span * 0.01) {
            bind(null).onPointerLeave(event)
            setHoverX(null)
            return
        }
        const rows = prepared.map((s) => {
            const known = s.points.filter((p) => p.v !== null)
            if (!known.length) return { s, point: null as TsPoint | null }
            const point = known[nearestIndex(known, t)]
            const near = resMs > 0 ? Math.abs(point.t - t) <= resMs * GAP_FACTOR : true
            return { s, point: near ? point : null }
        })
        const snapped = rows.find((r) => r.point)?.point?.t ?? t
        setHoverX(xOf(snapped))
        const node = (
            <div>
                <TipTitle>{dateTime(snapped)}</TipTitle>
                {rows.map(({ s, point }) => (
                    <div key={s.id}>
                        <TipRow
                            color={s.color}
                            label={s.label}
                            value={point && point.v !== null ? fmt(point.v) : 'بدون داده'}
                        />
                        {point && point.lo != null && point.hi != null && s.band && point.hi !== point.lo && (
                            <div className="pf-caption text-end text-muted-foreground" dir="ltr">
                                {fmt(point.lo)} – {fmt(point.hi)}
                            </div>
                        )}
                    </div>
                ))}
            </div>
        )
        bind(node).onPointerMove(event)
    }

    const onLeave = (event: React.PointerEvent<SVGSVGElement>) => {
        bind(null).onPointerLeave(event)
        if (event.pointerType === 'mouse') setHoverX(null)
    }

    const visibleMarkers = markers.filter((m) => m.t >= from && m.t <= to)

    return (
        <div ref={containerRef} className={cn('relative', className)}>
            <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1">
                {series.map((s) => (
                    <span key={s.id} className="pf-caption flex items-center gap-1.5 text-muted-foreground">
                        <i className="inline-block h-0.5 w-3.5 rounded-full" style={{ background: s.color }} />
                        {s.label}
                    </span>
                ))}
                {series.some((s) => s.band) && (
                    <span className="pf-caption flex items-center gap-1.5 text-muted-foreground">
                        <i className="inline-block h-2.5 w-3.5 rounded-sm bg-muted-foreground/25" />
                        کمترین تا بیشترین
                    </span>
                )}
                {unitLabel && <span className="pf-caption ms-auto text-muted-foreground">{unitLabel}</span>}
            </div>
            <div ref={wrapRef} className={cn('transition-opacity duration-150', loading && 'opacity-60')}>
                <svg
                    style={{ direction: 'ltr', touchAction: 'pan-y' }}
                    width={width}
                    height={height}
                    role="img"
                    aria-label={ariaLabel}
                    className="block max-w-none"
                    onPointerMove={onMove}
                    onPointerLeave={onLeave}
                >
                    {scale.ticks.map((t) => (
                        <g key={t}>
                            <line
                                x1={pad.left}
                                x2={width - pad.right}
                                y1={yOf(t)}
                                y2={yOf(t)}
                                stroke="hsl(var(--border))"
                                strokeWidth={1}
                            />
                            <text
                                x={pad.left - 7}
                                y={yOf(t)}
                                textAnchor="end"
                                dominantBaseline="middle"
                                fontSize={11}
                                fill="hsl(var(--muted-foreground))"
                            >
                                {tickLabel(t, kind)}
                            </text>
                        </g>
                    ))}
                    {xTicks.ticks.map((t) => (
                        <text
                            key={t}
                            x={xOf(t)}
                            y={height - 7}
                            textAnchor="middle"
                            fontSize={11}
                            fill="hsl(var(--muted-foreground))"
                        >
                            {timeTickLabel(t, xTicks.step)}
                        </text>
                    ))}

                    {thresholds
                        .filter((th) => th.value >= scale.min && th.value <= scale.max)
                        .map((th) => {
                            const color = THRESHOLD_COLOR[th.tone ?? 'neutral']
                            return (
                                <g key={`${th.value}-${th.label ?? ''}`}>
                                    <line
                                        x1={pad.left}
                                        x2={width - pad.right}
                                        y1={yOf(th.value)}
                                        y2={yOf(th.value)}
                                        stroke={color}
                                        strokeWidth={1}
                                        strokeDasharray="6 4"
                                        opacity={0.85}
                                    />
                                    {th.label && (
                                        <text
                                            x={width - pad.right - 4}
                                            y={yOf(th.value) - 4}
                                            textAnchor="end"
                                            fontSize={10.5}
                                            fill={color}
                                        >
                                            {th.label}
                                        </text>
                                    )}
                                </g>
                            )
                        })}

                    {layer}

                    {visibleMarkers.map((m, i) => (
                        <g key={`${m.t}-${i}`}>
                            <line
                                x1={xOf(m.t)}
                                x2={xOf(m.t)}
                                y1={pad.top}
                                y2={pad.top + plotH}
                                stroke={MARKER_COLOR[m.severity]}
                                strokeWidth={1}
                                strokeDasharray="2 3"
                                opacity={0.55}
                            />
                            <path
                                d={`M${xOf(m.t)},${pad.top + plotH - 9} l5,9 h-10 z`}
                                fill={MARKER_COLOR[m.severity]}
                            />
                            <circle
                                cx={xOf(m.t)}
                                cy={pad.top + plotH - 4}
                                r={9}
                                fill="transparent"
                                className="cursor-help"
                                onPointerMove={(e) => {
                                    e.stopPropagation()
                                    setHoverX(null)
                                    bind(
                                        <div>
                                            <TipTitle>{m.label}</TipTitle>
                                            <div className="pf-caption text-muted-foreground">{dateTime(m.t)}</div>
                                        </div>
                                    ).onPointerMove(e)
                                }}
                                onPointerLeave={(e) => bind(null).onPointerLeave(e)}
                            />
                        </g>
                    ))}

                    {hoverX !== null && (
                        <g pointerEvents="none">
                            <line
                                x1={hoverX}
                                x2={hoverX}
                                y1={pad.top}
                                y2={pad.top + plotH}
                                stroke="hsl(var(--foreground))"
                                strokeWidth={1}
                                opacity={0.35}
                            />
                            {prepared.map((s) => {
                                const t = from + ((hoverX - pad.left) / plotW) * span
                                const known = s.points.filter((p) => p.v !== null)
                                if (!known.length) return null
                                const point = known[nearestIndex(known, t)]
                                if (resMs > 0 && Math.abs(point.t - t) > resMs * GAP_FACTOR) return null
                                return (
                                    <circle
                                        key={s.id}
                                        cx={xOf(point.t)}
                                        cy={yOf(point.v as number)}
                                        r={3.5}
                                        fill={s.color}
                                        stroke="hsl(var(--card))"
                                        strokeWidth={1.5}
                                    />
                                )
                            })}
                        </g>
                    )}
                </svg>
            </div>
            {coverage !== null && coverage < 0.9 && (
                <p className="pf-caption mt-1 text-muted-foreground">
                    داده فقط برای {fnum(Math.max(1, Math.round(coverage * 100)))}٪ از این بازه ثبت شده؛ بخش‌های بدون
                    داده خالی نمایش داده می‌شوند و درون‌یابی نشده‌اند.
                </p>
            )}
            {element}
        </div>
    )
}
