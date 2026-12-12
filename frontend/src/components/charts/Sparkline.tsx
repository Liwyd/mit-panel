import { useMemo } from 'react'
import { cn } from '@/lib/utils'
import type { TsPoint } from './TimeSeriesChart'

/**
 * A card-sized trend line: no axes, no tooltip. Missing samples leave a gap
 * (points further apart than 2.5x the resolution are not joined), and the
 * newest value gets a dot. `min`/`max` pin the scale (e.g. 0-100 for a
 * percentage); without them it fits the data.
 */
export function Sparkline({
    points,
    from,
    to,
    resMs,
    min,
    max,
    width = 96,
    height = 28,
    color = 'var(--pf-s1)',
    className,
}: {
    points: TsPoint[]
    from: number
    to: number
    resMs: number
    min?: number
    max?: number
    width?: number
    height?: number
    color?: string
    className?: string
}) {
    const drawn = useMemo(() => {
        const known = points.filter((p) => p.v !== null && p.t >= from - resMs && p.t <= to + resMs)
        if (known.length === 0) return null
        let lo = min ?? Math.min(...known.map((p) => p.v as number))
        let hi = max ?? Math.max(...known.map((p) => p.v as number))
        if (!(hi > lo)) {
            lo -= 1
            hi += 1
        }
        const span = Math.max(1, to - from)
        const x = (t: number) => 2 + ((t - from) / span) * (width - 4)
        const y = (v: number) => 2 + (1 - (v - lo) / (hi - lo)) * (height - 4)
        const limit = resMs > 0 ? resMs * 2.5 : Infinity
        let path = ''
        let run: string[] = []
        let previous: TsPoint | null = null
        const flush = () => {
            if (run.length > 1) path += `M${run.join('L')}`
            else if (run.length === 1) path += `M${run[0]}h0.01`
            run = []
        }
        for (const p of known) {
            if (previous && p.t - previous.t > limit) flush()
            run.push(`${x(p.t).toFixed(1)},${y(p.v as number).toFixed(1)}`)
            previous = p
        }
        flush()
        const last = known[known.length - 1]
        return { path, lastX: x(last.t), lastY: y(last.v as number) }
    }, [points, from, to, resMs, min, max, width, height])

    if (!drawn) {
        return <span className={cn('block rounded bg-muted/50', className)} style={{ width, height }} aria-hidden />
    }
    return (
        <svg width={width} height={height} className={cn('block shrink-0', className)} style={{ direction: 'ltr' }} aria-hidden>
            <path d={drawn.path} fill="none" stroke={color} strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round" />
            <circle cx={drawn.lastX} cy={drawn.lastY} r={2.2} fill={color} />
        </svg>
    )
}
