import { useMemo } from 'react'
import { fnum, formatDecimal, formatPercent } from '../format'
import { HistoryChart, type SeriesSpec, type StatsSpec } from '../HistoryChart'
import type { TabProps } from '../tabTypes'

const CPU: SeriesSpec[] = [{ metric: 'cpu', label: 'مصرف CPU', color: 'var(--pf-s1)', area: true, band: true }]
const CPU_STATS: StatsSpec = { limit: 90, format: (v) => formatPercent(v, 1) }
const BREAKDOWN: SeriesSpec[] = [
    { metric: 'cpu_user', label: 'کاربر (user)', color: 'var(--pf-s1)' },
    { metric: 'cpu_sys', label: 'سیستم (system)', color: 'var(--pf-s2)' },
    { metric: 'cpu_iowait', label: 'انتظار I/O (iowait)', color: 'var(--pf-s3)' },
    { metric: 'cpu_steal', label: 'دزدیده‌شده (steal)', color: 'var(--mon-c4)' },
]
const LOAD: SeriesSpec[] = [{ metric: 'load1', label: 'Load (میانگین ۱ دقیقه)', color: 'var(--pf-s1)', area: true, band: true }]
const PSI: SeriesSpec[] = [{ metric: 'psi_cpu10', label: 'فشار CPU (some، ۱۰ ثانیه)', color: 'var(--pf-s1)', area: true }]

export function CpuTab({ detail, range, events }: TabProps) {
    const cores = detail.latest?.cpu_cores ?? null
    const loadLines = useMemo(
        () => (cores ? [{ value: cores, label: `${fnum(cores)} هسته`, tone: 'warning' as const }] : []),
        [cores]
    )
    const common = { serverId: detail.id, range, events, markerKinds: ['cpu_high', 'cpu_pressure', 'reboot_detected'] }
    return (
        <div className="space-y-5 md:space-y-6">
            <HistoryChart
                {...common}
                title="مصرف CPU"
                subtitle="میانگین هر بازه با محدوده‌ی کمترین تا بیشترین"
                specs={CPU}
                kind="percent"
                yMin={0}
                yMax={100}
                thresholds={[
                    { value: 80, label: 'هشدار ۸۰٪', tone: 'warning' },
                    { value: 90, label: 'بحرانی ۹۰٪', tone: 'critical' },
                ]}
                stats={CPU_STATS}
                help="اوج از بیشترین مقدار هر بازه، میانگین و صدک ۹۵ از میانگین بازه‌ها حساب می‌شود. بازه‌های بدون داده نه صفر حساب می‌شوند و نه بیکار؛ «پوشش داده» می‌گوید چه بخشی از بازه نمونه دارد."
            />
            <div className="grid gap-5 md:gap-6 xl:grid-cols-2">
                <HistoryChart
                    {...common}
                    title="تفکیک مصرف"
                    specs={BREAKDOWN}
                    kind="percent"
                    yMin={0}
                    yMax={100}
                    help="user کار برنامه‌هاست، system کار هسته، iowait انتظار برای دیسک و steal زمانی که میزبان مجازی‌ساز CPU را از این ماشین گرفته؛ steal بالا یعنی مشکل از سمت ارائه‌دهنده است."
                />
                <HistoryChart
                    {...common}
                    title="Load در برابر تعداد هسته‌ها"
                    subtitle={cores ? `${fnum(cores)} هسته` : 'تعداد هسته‌ها گزارش نشده'}
                    specs={LOAD}
                    kind="plain"
                    yMin={0}
                    format={(v) => formatDecimal(v, 2)}
                    thresholds={loadLines}
                    help="Load تعداد میانگین پردازه‌های آماده‌ی اجرا یا منتظر دیسک است. تا حدود تعداد هسته‌ها عادی است؛ پایدارِ بالاتر از آن یعنی صف."
                />
            </div>
            <HistoryChart
                {...common}
                title="فشار CPU (PSI)"
                specs={PSI}
                kind="percent"
                yMin={0}
                help="PSI درصد زمانی است که دست‌کم یک پردازه آماده‌ی اجرا بوده ولی CPU نگرفته. برخلاف درصد مصرف، مستقیماً نشان می‌دهد کاری منتظر مانده یا نه."
            />
        </div>
    )
}
