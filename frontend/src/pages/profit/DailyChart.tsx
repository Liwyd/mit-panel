import { useId, useMemo, useRef } from 'react'
import type { ProfitDay } from '@/lib/api'
import { axisScale, fa, faDec, monthName, splitDayRevenue, tickLabel } from './format'
import { useElementWidth } from './useElementWidth'
import { TipRow, TipTitle, useChartTip } from './useChartTip'
import { Gb, Money } from './parts'

/**
 * Revenue per day of the selected month: one thin bar a day, stacked into the
 * cash/wallet part and the credit part, days that have not happened yet left
 * empty, and a dashed line at the average of the days so far. Time runs left to
 * right (dir="ltr" on the SVG), like every chart on the page.
 */
const CASH_COLOR = 'var(--pf-s1)'
const CREDIT_COLOR = 'var(--pf-s2)'
const HEIGHT = 240
const PAD = { top: 12, right: 8, bottom: 28, left: 40 }

export function DailyChart({ days, monthKey }: { days: ProfitDay[]; monthKey: string }) {
    const wrapRef = useRef<HTMLDivElement>(null)
    const width = useElementWidth(wrapRef)
    const { containerRef, bind, element } = useChartTip()
    const clipId = useId().replace(/:/g, '')

    const past = useMemo(() => days.filter((d) => !d.future), [days])
    const average = past.length ? past.reduce((sum, d) => sum + d.revenue, 0) / past.length : 0
    const scale = useMemo(
        () => axisScale(Math.min(0, ...days.map((d) => d.revenue)), Math.max(1, ...days.map((d) => d.revenue)), 5),
        [days]
    )

    const plotW = width - PAD.left - PAD.right
    const plotH = HEIGHT - PAD.top - PAD.bottom
    const slot = plotW / days.length
    const barW = Math.max(2, Math.min(14, slot - 4))
    const y = (value: number) => PAD.top + (1 - (value - scale.min) / (scale.max - scale.min)) * plotH
    const zero = y(0)
    const month = monthName(monthKey)

    return (
        <div ref={containerRef} className="relative">
            <p className="pf-caption mb-2 text-muted-foreground">{scale.unit}</p>
            <div ref={wrapRef}>
                <svg
                    style={{ direction: 'ltr' }}
                    width={width}
                    height={HEIGHT}
                    role="img"
                    aria-label={`درآمد فروش روزانه ${month}، نقدی و اعتباری`}
                    className="block"
                >
                    {scale.ticks.map((t) => (
                        <g key={t}>
                            <line x1={PAD.left} x2={width - PAD.right} y1={y(t)} y2={y(t)} stroke="hsl(var(--border))" />
                            <text
                                x={PAD.left - 8}
                                y={y(t)}
                                textAnchor="end"
                                dominantBaseline="middle"
                                fontSize={11}
                                fill="hsl(var(--muted-foreground))"
                            >
                                {tickLabel(t, scale.divisor)}
                            </text>
                        </g>
                    ))}
                    <line x1={PAD.left} x2={width - PAD.right} y1={zero} y2={zero} stroke="hsl(var(--muted-foreground) / 0.45)" />
                    {days.map((d, i) => {
                        const x0 = PAD.left + i * slot
                        const x = x0 + (slot - barW) / 2
                        const top = y(d.revenue)
                        const { cash, credit } = splitDayRevenue(d)
                        const cashTop = y(cash)
                        const creditTop = y(cash + credit)
                        const showLabel = d.day === 1 || d.day % 5 === 0
                        const tipNode = (
                            <div>
                                <TipTitle>
                                    {fa(d.day)} {month}
                                </TipTitle>
                                <TipRow label="درآمد فروش" value={<Money value={d.revenue} />} />
                                <TipRow label="هزینه گیگ‌ها" value={<Money value={d.cost} />} />
                                <TipRow label="سود ناخالص" value={<Money value={d.profit} />} />
                                <TipRow label="هزینه ثبت‌شده سرورها" value={<Money value={d.server_actual_cost} />} />
                                <TipRow label="برآورد سرورها" value={<Money value={d.server_estimated_cost} />} />
                                <TipRow label="هزینه ثابت دستی" value={<Money value={d.manual_fixed_cost} />} />
                                <TipRow label="سود خالص با برآورد" value={<Money value={d.net_profit} />} />
                                <TipRow color={CREDIT_COLOR} label="فروش اعتباری" value={<Money value={d.credit_revenue} />} />
                                <TipRow color={CASH_COLOR} label="فروش نقدی/کیف پول" value={<Money value={d.revenue - d.credit_revenue} />} />
                                <TipRow label="حجم فروخته‌شده" value={<Gb value={d.gb_sold} />} />
                            </div>
                        )
                        const barId = `${clipId}-${d.day}`
                        return (
                            <g key={d.day}>
                                {!d.future && Math.abs(top - zero) >= 0.5 && (
                                    <>
                                        {/* One rounded outline clips both parts, so the stack reads as one bar. */}
                                        <clipPath id={barId}>
                                            <rect
                                                x={x}
                                                y={Math.min(top, zero)}
                                                width={barW}
                                                height={Math.abs(top - zero)}
                                                rx={Math.min(3, barW / 2)}
                                            />
                                        </clipPath>
                                        <g clipPath={`url(#${barId})`}>
                                            {Math.abs(cashTop - zero) > 0 && (
                                                <rect
                                                    x={x}
                                                    y={Math.min(cashTop, zero)}
                                                    width={barW}
                                                    height={Math.abs(cashTop - zero)}
                                                    fill={CASH_COLOR}
                                                />
                                            )}
                                            {credit > 0 && (
                                                <rect
                                                    x={x}
                                                    y={creditTop}
                                                    width={barW}
                                                    height={cashTop - creditTop}
                                                    fill={CREDIT_COLOR}
                                                />
                                            )}
                                        </g>
                                    </>
                                )}
                                {showLabel && (
                                    <text
                                        x={x0 + slot / 2}
                                        y={HEIGHT - 8}
                                        textAnchor="middle"
                                        fontSize={11}
                                        fill="hsl(var(--muted-foreground))"
                                    >
                                        {fa(d.day)}
                                    </text>
                                )}
                                {!d.future && (
                                    <rect
                                        x={x0}
                                        y={PAD.top}
                                        width={slot}
                                        height={plotH}
                                        fill="transparent"
                                        tabIndex={0}
                                        aria-label={`${fa(d.day)} ${month}: ${fa(d.revenue)} تومان، که ${fa(d.credit_revenue)} تومان اعتباری`}
                                        className="outline-none focus-visible:stroke-[hsl(var(--ring))] focus-visible:[stroke-width:2px]"
                                        {...bind(tipNode)}
                                    />
                                )}
                            </g>
                        )
                    })}
                    {average > 0 && (
                        <g pointerEvents="none">
                            <line
                                x1={PAD.left}
                                x2={width - PAD.right}
                                y1={y(average)}
                                y2={y(average)}
                                stroke="hsl(var(--foreground) / 0.55)"
                                strokeWidth={1}
                                strokeDasharray="4 4"
                            />
                        </g>
                    )}
                </svg>
            </div>
            <ul className="pf-caption mt-2 flex flex-wrap items-center gap-x-5 gap-y-1 text-muted-foreground">
                <li className="flex items-center gap-2">
                    <i className="inline-block h-2.5 w-2.5 rounded-[3px]" style={{ background: CASH_COLOR }} />
                    نقدی و کیف پول
                </li>
                <li className="flex items-center gap-2">
                    <i className="inline-block h-2.5 w-2.5 rounded-[3px]" style={{ background: CREDIT_COLOR }} />
                    اعتباری
                </li>
                <li className="flex items-center gap-2">
                    <svg width="18" height="2" aria-hidden style={{ direction: 'ltr' }}>
                        <line x1="0" x2="18" y1="1" y2="1" stroke="hsl(var(--foreground) / 0.55)" strokeDasharray="4 4" />
                    </svg>
                    میانگین روزانه: <span className="font-bold text-foreground">{faDec(average / scale.divisor)}</span>{' '}
                    {scale.unit}
                </li>
            </ul>
            {element}
        </div>
    )
}
