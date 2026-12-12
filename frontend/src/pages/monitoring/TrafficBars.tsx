import { useMemo, useRef } from 'react'
import type { MonTrafficDay } from '@/types'
import { formatBytes, jalaliShort, niceScale, tickLabel, toMs } from './format'
import { useElementWidth } from '../profit/useElementWidth'
import { TipRow, TipTitle, useChartTip } from '../profit/useChartTip'

const HEIGHT = 240
const PAD = { top: 10, right: 10, bottom: 28, left: 64 }
const RX = 'var(--pf-s1)'
const TX = 'var(--pf-s2)'

/** The API's days are UTC days; noon UTC is the same calendar day in Tehran. */
function dayMs(day: string): number | null {
    return /^\d{4}-\d{2}-\d{2}$/.test(day) ? Date.parse(`${day}T12:00:00Z`) : toMs(day)
}

/**
 * Daily download and upload totals, two bars per day on one byte axis. A day
 * without a figure is left empty (not drawn as zero) and says so in its tip.
 */
export function TrafficBars({ days }: { days: MonTrafficDay[] }) {
    const wrapRef = useRef<HTMLDivElement>(null)
    const available = useElementWidth(wrapRef, 640)
    const { containerRef, bind, element } = useChartTip()

    const rows = useMemo(
        () =>
            days
                .map((d) => ({ ...d, at: dayMs(d.day) }))
                .filter((d): d is MonTrafficDay & { at: number } => d.at !== null)
                .sort((a, b) => a.at - b.at),
        [days]
    )
    const scale = useMemo(() => {
        const top = Math.max(1, ...rows.map((r) => Math.max(r.rx ?? 0, r.tx ?? 0)))
        return niceScale(0, top, 'bytes', 4)
    }, [rows])

    const width = Math.max(available, PAD.left + PAD.right + rows.length * 18)
    const plotW = width - PAD.left - PAD.right
    const plotH = HEIGHT - PAD.top - PAD.bottom
    const slot = plotW / Math.max(1, rows.length)
    const barW = Math.max(3, Math.min(16, (slot - 6) / 2))
    const y = (v: number) => PAD.top + (1 - v / (scale.max || 1)) * plotH
    const stride = Math.max(1, Math.ceil(46 / slot))

    const totalRx = rows.reduce((sum, r) => sum + (r.rx ?? 0), 0)
    const totalTx = rows.reduce((sum, r) => sum + (r.tx ?? 0), 0)

    return (
        <div ref={containerRef} className="relative">
            <div className="mb-2 flex flex-wrap items-center gap-x-5 gap-y-1">
                <span className="pf-caption flex items-center gap-1.5 text-muted-foreground">
                    <i className="inline-block h-2.5 w-2.5 rounded-[3px]" style={{ background: RX }} />
                    دریافت: <bdi dir="ltr" className="font-bold text-foreground">{formatBytes(totalRx)}</bdi>
                </span>
                <span className="pf-caption flex items-center gap-1.5 text-muted-foreground">
                    <i className="inline-block h-2.5 w-2.5 rounded-[3px]" style={{ background: TX }} />
                    ارسال: <bdi dir="ltr" className="font-bold text-foreground">{formatBytes(totalTx)}</bdi>
                </span>
                <span className="pf-caption ms-auto text-muted-foreground">جمع روزهای نمایش‌داده‌شده</span>
            </div>
            <div ref={wrapRef} className="overflow-x-auto">
                <svg
                    style={{ direction: 'ltr' }}
                    width={width}
                    height={HEIGHT}
                    role="img"
                    aria-label="نمودار ترافیک روزانه‌ی دریافت و ارسال"
                    className="block max-w-none"
                >
                    {scale.ticks.map((t) => (
                        <g key={t}>
                            <line x1={PAD.left} x2={width - PAD.right} y1={y(t)} y2={y(t)} stroke="hsl(var(--border))" strokeWidth={1} />
                            <text x={PAD.left - 7} y={y(t)} textAnchor="end" dominantBaseline="middle" fontSize={11} fill="hsl(var(--muted-foreground))">
                                {tickLabel(t, 'bytes')}
                            </text>
                        </g>
                    ))}
                    {rows.map((row, i) => {
                        const x0 = PAD.left + i * slot
                        const gx = x0 + (slot - (barW * 2 + 2)) / 2
                        const tipNode = (
                            <div>
                                <TipTitle>{jalaliShort(row.at)}</TipTitle>
                                <TipRow color={RX} label="دریافت" value={row.rx === null ? 'بدون داده' : formatBytes(row.rx)} />
                                <TipRow color={TX} label="ارسال" value={row.tx === null ? 'بدون داده' : formatBytes(row.tx)} />
                            </div>
                        )
                        return (
                            <g key={row.day}>
                                {row.rx !== null && (
                                    <rect x={gx} y={y(row.rx)} width={barW} height={Math.max(0, PAD.top + plotH - y(row.rx))} rx={2} fill={RX} />
                                )}
                                {row.tx !== null && (
                                    <rect x={gx + barW + 2} y={y(row.tx)} width={barW} height={Math.max(0, PAD.top + plotH - y(row.tx))} rx={2} fill={TX} />
                                )}
                                {(rows.length - 1 - i) % stride === 0 && (
                                    <text x={x0 + slot / 2} y={HEIGHT - 9} textAnchor="middle" fontSize={11} fill="hsl(var(--muted-foreground))">
                                        {jalaliShort(row.at)}
                                    </text>
                                )}
                                <rect
                                    x={x0}
                                    y={PAD.top}
                                    width={slot}
                                    height={plotH}
                                    fill="transparent"
                                    tabIndex={0}
                                    aria-label={`${jalaliShort(row.at)}: دریافت ${formatBytes(row.rx)}، ارسال ${formatBytes(row.tx)}`}
                                    className="outline-none focus-visible:stroke-[hsl(var(--ring))] focus-visible:[stroke-width:2px]"
                                    {...bind(tipNode)}
                                />
                            </g>
                        )
                    })}
                </svg>
            </div>
            {rows.length === 0 && <p className="pf-body py-6 text-center text-muted-foreground">داده‌ای برای این بازه ثبت نشده</p>}
            {element}
        </div>
    )
}
