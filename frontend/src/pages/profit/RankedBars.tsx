import type { ReactNode } from 'react'
import { useChartTip } from './useChartTip'
import { signedBarGeometry, signedBarScale } from './rankedBarsScale'

/**
 * Horizontal ranked bars: a label, a signed bar growing from a shared zero
 * axis, and the value at the tip. Each row is its own tooltip target. Using a
 * shared axis keeps negative adjustments visible instead of collapsing them
 * to zero width.
 */
export interface RankedRow {
    key: string
    label: string
    value: number
    /** What is printed at the tip of the bar. */
    display: ReactNode
    /** Shown in the tooltip on hover or focus. */
    tip: ReactNode
    /** CSS colour of this bar. */
    color: string
}

export function RankedBars({ rows, ariaLabel }: { rows: RankedRow[]; ariaLabel: string }) {
    const { containerRef, bind, element } = useChartTip()
    const scale = signedBarScale(rows.map((row) => row.value))

    return (
        <div ref={containerRef} className="relative">
            <ul className="space-y-3" aria-label={ariaLabel}>
                {rows.map((row) => (
                    <li
                        key={row.key}
                        tabIndex={0}
                        className="rounded-md outline-none focus-visible:ring-2 focus-visible:ring-ring"
                        {...bind(row.tip)}
                    >
                        <div className="pf-body flex items-baseline justify-between gap-3">
                            <span className="min-w-0">{row.label}</span>
                            <span className="shrink-0 font-bold">{row.display}</span>
                        </div>
                        <div className="relative mt-1.5 h-2 w-full rounded-full bg-muted-foreground/10" dir="ltr">
                            <div
                                aria-hidden="true"
                                className="absolute inset-y-0 w-px bg-muted-foreground/40"
                                style={{ left: `${scale.zeroPercent}%` }}
                            />
                            {row.value !== 0 && (
                                <div
                                    className="absolute inset-y-0 rounded-full"
                                    style={{
                                        left: `${signedBarGeometry(row.value, scale).leftPercent}%`,
                                        width: `${signedBarGeometry(row.value, scale).widthPercent}%`,
                                        background: row.color,
                                    }}
                                />
                            )}
                        </div>
                    </li>
                ))}
            </ul>
            {element}
        </div>
    )
}
