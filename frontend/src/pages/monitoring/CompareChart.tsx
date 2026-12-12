import { useMemo, useState } from 'react'
import { TimeSeriesChart, type TsSeries } from '@/components/charts/TimeSeriesChart'
import type { MonFleetServer, MonRange } from '@/types'
import { fnum, formatRate, rateValue, type UnitKind } from './format'
import { useHistory } from './hooks'
import { NativeSelect, ErrorState, Empty } from './parts'
import { mapPoints, pointsOf, SERIES_COLORS, windowOf } from './series'

interface MetricDef {
    key: string
    label: string
    kind: UnitKind
    yMax?: number
    /** Raw API value -> the number the chart draws (a unit change). */
    convert?: (value: number) => number
    format?: (value: number) => string
    unitLabel?: string
}

const METRICS: MetricDef[] = [
    { key: 'cpu', label: 'مصرف CPU', kind: 'percent', yMax: 100 },
    { key: 'mem_used_pct', label: 'درصد مصرف RAM', kind: 'percent', yMax: 100 },
    { key: 'disk_used_pct', label: 'درصد پر بودن دیسک', kind: 'percent', yMax: 100 },
    { key: 'load1', label: 'Load (میانگین ۱ دقیقه)', kind: 'plain' },
    { key: 'psi_cpu10', label: 'فشار CPU (PSI)', kind: 'percent' },
    { key: 'psi_mem10', label: 'فشار حافظه (PSI)', kind: 'percent' },
    { key: 'psi_io10', label: 'فشار I/O (PSI)', kind: 'percent' },
    { key: 'mem_avail', label: 'RAM در دسترس', kind: 'bytes' },
    { key: 'swap_used', label: 'Swap مصرفی', kind: 'bytes' },
    { key: 'disk_read_bps', label: 'خواندن دیسک', kind: 'bytes_ps' },
    { key: 'disk_write_bps', label: 'نوشتن دیسک', kind: 'bytes_ps' },
    {
        key: 'net_rx_bps',
        label: 'دریافت شبکه',
        kind: 'plain',
        convert: (v) => rateValue(v, 'mbps'),
        format: (v) => formatRate(v, 'mbps'),
        unitLabel: 'Mbps',
    },
    {
        key: 'net_tx_bps',
        label: 'ارسال شبکه',
        kind: 'plain',
        convert: (v) => rateValue(v, 'mbps'),
        format: (v) => formatRate(v, 'mbps'),
        unitLabel: 'Mbps',
    },
    { key: 'tcp_retrans_pct', label: 'ارسال مجدد TCP', kind: 'percent' },
    { key: 'conntrack_pct', label: 'جدول Conntrack', kind: 'percent', yMax: 100 },
]

/** One metric, one line per ticked server, on a shared axis. */
export function CompareChart({
    servers,
    selected,
    range,
}: {
    servers: MonFleetServer[]
    selected: number[]
    range: MonRange
}) {
    const [metricKey, setMetricKey] = useState('cpu')
    const metric = METRICS.find((m) => m.key === metricKey) ?? METRICS[0]
    const history = useHistory(selected, [metric.key], range)
    const span = useMemo(() => windowOf(history.data), [history.data])

    const series = useMemo<TsSeries[]>(
        () =>
            selected.map((id, i) => {
                const raw = pointsOf(history.data, id, metric.key)
                return {
                    id: String(id),
                    label: servers.find((s) => s.id === id)?.name ?? `#${fnum(id)}`,
                    color: SERIES_COLORS[i % SERIES_COLORS.length],
                    points: metric.convert ? mapPoints(raw, metric.convert) : raw,
                }
            }),
        [selected, history.data, metric, servers]
    )

    return (
        <div className="space-y-3">
            <NativeSelect label="شاخص مقایسه" value={metricKey} onChange={setMetricKey} className="w-full sm:w-64">
                {METRICS.map((m) => (
                    <option key={m.key} value={m.key}>
                        {m.label}
                    </option>
                ))}
            </NativeSelect>
            {selected.length === 0 ? (
                <Empty>برای مقایسه، چند سرور را در جدول بالا تیک بزنید (تا {fnum(8)} سرور).</Empty>
            ) : history.error && !history.data ? (
                <ErrorState message={history.error} onRetry={history.reload} compact />
            ) : (
                <TimeSeriesChart
                    series={series}
                    from={span?.from ?? 0}
                    to={span?.to ?? 1}
                    resMs={span?.resMs ?? 0}
                    kind={metric.kind}
                    format={metric.format}
                    yMin={metric.kind === 'percent' || metric.kind === 'plain' ? 0 : undefined}
                    yMax={metric.yMax}
                    loading={history.loading || history.stale}
                    unitLabel={metric.unitLabel}
                    ariaLabel={`مقایسه‌ی ${metric.label} بین سرورهای انتخاب‌شده`}
                />
            )}
        </div>
    )
}
