import { Info } from 'lucide-react'
import { formatBytes, formatPercent } from '../format'
import { HistoryChart, type SeriesSpec } from '../HistoryChart'
import { Banner } from '../parts'
import type { TabProps } from '../tabTypes'

const AVAIL: SeriesSpec[] = [{ metric: 'mem_avail', label: 'RAM در دسترس', color: 'var(--pf-s3)', area: true, band: true }]
const USED: SeriesSpec[] = [{ metric: 'mem_used_pct', label: 'RAM مصرفی', color: 'var(--pf-s1)', area: true, band: true }]
const SWAP: SeriesSpec[] = [{ metric: 'swap_used', label: 'Swap مصرفی', color: 'var(--pf-s2)', area: true }]
const SWAP_IO: SeriesSpec[] = [
    { metric: 'swapin_ps', label: 'خواندن از swap', color: 'var(--pf-s1)' },
    { metric: 'swapout_ps', label: 'نوشتن در swap', color: 'var(--pf-s2)' },
]
const PSI: SeriesSpec[] = [
    { metric: 'psi_mem10', label: 'some (کمی از پردازه‌ها منتظر)', color: 'var(--pf-s1)' },
    { metric: 'psi_memfull10', label: 'full (همه منتظر)', color: 'var(--pf-s2)' },
]

const MARKERS = ['oom_kill', 'container_oom', 'mem_low', 'reboot_detected']

export function MemoryTab({ detail, range, events }: TabProps) {
    const total = detail.latest?.mem_total ?? null
    const swapTotal = detail.latest?.swap_total ?? null
    const noSwap = swapTotal === 0
    const common = { serverId: detail.id, range, events, markerKinds: MARKERS }
    const oomCount = (events ?? []).filter((e) => e.kind === 'oom_kill' || e.kind === 'container_oom').length

    return (
        <div className="space-y-5 md:space-y-6">
            {noSwap && (
                <Banner tone="info" icon={<Info className="h-4 w-4 shrink-0" />}>
                    این سرور swap ندارد. وقتی حافظه تمام شود، هسته به‌جای کند شدن تدریجی، پردازه‌ها را با OOM kill می‌کشد؛
                    بنابراین حافظه‌ی در دسترس را با دقت بیشتری دنبال کنید.
                </Banner>
            )}
            <div className="grid gap-5 md:gap-6 xl:grid-cols-2">
                <HistoryChart
                    {...common}
                    title="RAM در دسترس"
                    subtitle={total ? `از ${formatBytes(total)}` : undefined}
                    specs={AVAIL}
                    kind="bytes"
                    yMin={0}
                    yMax={total ?? undefined}
                    help="«در دسترس» (available) حافظه‌ای است که بدون فشار آوردن به سیستم می‌توان داد و کش قابل‌آزادسازی را هم شامل می‌شود؛ شاخص درست‌تری از free است. مثلث‌ها رویدادهای OOM و کمبود حافظه‌اند."
                />
                <HistoryChart
                    {...common}
                    title="درصد مصرف RAM"
                    specs={USED}
                    kind="percent"
                    yMin={0}
                    yMax={100}
                    thresholds={[
                        { value: 90, label: 'هشدار ۹۰٪', tone: 'warning' },
                        { value: 95, label: 'بحرانی ۹۵٪', tone: 'critical' },
                    ]}
                    format={(v) => formatPercent(v, 1)}
                    help={`مصرف = ۱ − (در دسترس ÷ کل). تعداد رویدادهای OOM ثبت‌شده برای این سرور: ${oomCount}.`}
                />
            </div>

            {!noSwap && (
                <div className="grid gap-5 md:gap-6 xl:grid-cols-2">
                    <HistoryChart
                        {...common}
                        title="Swap مصرفی"
                        subtitle={swapTotal ? `از ${formatBytes(swapTotal)}` : undefined}
                        specs={SWAP}
                        kind="bytes"
                        yMin={0}
                        yMax={swapTotal ?? undefined}
                        help="مصرف کم و ثابت swap معمولاً بی‌خطر است؛ مهم نرخ جابه‌جایی است."
                    />
                    <HistoryChart
                        {...common}
                        title="نرخ جابه‌جایی swap"
                        specs={SWAP_IO}
                        kind="plain"
                        yMin={0}
                        unitLabel="صفحه در ثانیه"
                        help="خواندن و نوشتن پیوسته‌ی swap (صدها صفحه در ثانیه) یعنی سیستم برای جا دادن حافظه دائماً دیسک را درگیر می‌کند و کند می‌شود (thrashing)."
                    />
                </div>
            )}

            <HistoryChart
                {...common}
                title="فشار حافظه (PSI)"
                specs={PSI}
                kind="percent"
                yMin={0}
                help="some یعنی دست‌کم یک پردازه برای حافظه منتظر مانده و full یعنی همه‌ی پردازه‌ها متوقف بوده‌اند. هر مقدار پایدارِ بالای چند درصد نشانه‌ی کمبود حافظه است."
            />
        </div>
    )
}
