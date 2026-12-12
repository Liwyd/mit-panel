import { useMemo, useState } from 'react'
import { monitoringAPI } from '@/lib/api'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { cn } from '@/lib/utils'
import { Num, SectionCard } from '../../profit/parts'
import { DASH, formatBytes, formatDuration, formatPercent } from '../format'
import { useAsync } from '../hooks'
import { Chip, Empty, ErrorState, Help, NativeSelect, Rel } from '../parts'
import { topProcessesOf, type TabProps } from '../tabTypes'
import type { MonProcessAgg } from '@/types'

type AggSort = 'avg_cpu' | 'max_cpu' | 'max_rss'

const SORTS: { key: AggSort; label: string }[] = [
    { key: 'avg_cpu', label: 'میانگین CPU' },
    { key: 'max_cpu', label: 'اوج CPU' },
    { key: 'max_rss', label: 'اوج حافظه' },
]

export function ProcessesTab({ detail }: TabProps) {
    const current = useMemo(
        () => [...topProcessesOf(detail)].sort((a, b) => (b.cpu_pct ?? -1) - (a.cpu_pct ?? -1)),
        [detail]
    )
    const agg = useAsync(() => monitoringAPI.processes(detail.id, '24h'), `processes:${detail.id}`, {
        keepPrevious: false,
    })
    const [sort, setSort] = useState<AggSort>('avg_cpu')
    const rows = useMemo<MonProcessAgg[]>(
        () => [...(agg.data?.processes ?? [])].sort((a, b) => (b[sort] ?? -1) - (a[sort] ?? -1)),
        [agg.data, sort]
    )
    const topTs = Array.isArray(detail.top) ? null : detail.top?.ts ?? null

    return (
        <div className="space-y-5 md:space-y-6">
            <SectionCard
                title="پرمصرف‌ترین پردازه‌ها (اکنون)"
                subtitle={topTs ? <>آخرین اسنپ‌شات: <Rel ts={topTs} /></> : 'ترکیب پرمصرف‌ترین‌ها از نظر CPU و حافظه'}
            >
                {current.length === 0 ? (
                    <Empty>هنوز فهرست پردازه‌ها گزارش نشده است (هر ۶۰ ثانیه یک‌بار به‌روز می‌شود).</Empty>
                ) : (
                    <Table>
                        <TableHeader>
                            <TableRow className="hover:bg-transparent">
                                {['پردازه', 'PID', 'CPU', 'حافظه (RSS)', 'مدت اجرا', 'کانتینر'].map((h, i) => (
                                    <TableHead key={h} className={cn('pf-body whitespace-nowrap px-3 font-bold', i === 0 || i === 5 ? 'text-start' : 'text-end')}>{h}</TableHead>
                                ))}
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {current.map((p) => (
                                <TableRow key={`${p.pid}-${p.name}`}>
                                    <TableCell className="pf-body whitespace-nowrap px-3 text-start font-bold"><Num>{p.name}</Num></TableCell>
                                    <TableCell className="pf-body px-3 text-end"><Num>{p.pid}</Num></TableCell>
                                    <TableCell className="pf-body px-3 text-end"><Num>{formatPercent(p.cpu_pct, 1)}</Num></TableCell>
                                    <TableCell className="pf-body whitespace-nowrap px-3 text-end"><Num>{formatBytes(p.rss)}</Num></TableCell>
                                    <TableCell className="pf-body whitespace-nowrap px-3 text-end">{p.uptime_s != null ? formatDuration(p.uptime_s) : DASH}</TableCell>
                                    <TableCell className="pf-body px-3 text-start">{p.container ? <Chip><Num>{p.container}</Num></Chip> : <span className="text-muted-foreground">{DASH}</span>}</TableCell>
                                </TableRow>
                            ))}
                        </TableBody>
                    </Table>
                )}
                <Help>برای حفظ حریم خصوصی، عامل فقط نام پردازه را می‌فرستد؛ خط فرمان و متغیرهای محیطی هرگز جمع‌آوری یا نمایش داده نمی‌شوند.</Help>
            </SectionCard>

            <SectionCard
                title="جمع‌بندی ۲۴ ساعت گذشته"
                subtitle="هر پردازه با میانگین و اوج مصرف در نمونه‌های ثبت‌شده"
                action={
                    <NativeSelect label="مرتب‌سازی" value={sort} onChange={(v) => setSort(v as AggSort)} className="h-9">
                        {SORTS.map((s) => (
                            <option key={s.key} value={s.key}>
                                بر پایه‌ی {s.label}
                            </option>
                        ))}
                    </NativeSelect>
                }
            >
                {agg.error && !agg.data ? (
                    <ErrorState message={agg.error} onRetry={agg.reload} compact />
                ) : agg.loading ? (
                    <div className="h-40 animate-pulse rounded-lg bg-muted" aria-busy="true" />
                ) : rows.length === 0 ? (
                    <Empty>برای ۲۴ ساعت گذشته داده‌ی پردازه‌ای ثبت نشده است.</Empty>
                ) : (
                    <Table>
                        <TableHeader>
                            <TableRow className="hover:bg-transparent">
                                {['پردازه', 'کانتینر', 'میانگین CPU', 'اوج CPU', 'اوج حافظه'].map((h, i) => (
                                    <TableHead key={h} className={cn('pf-body whitespace-nowrap px-3 font-bold', i < 2 ? 'text-start' : 'text-end')}>{h}</TableHead>
                                ))}
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {rows.map((p) => (
                                <TableRow key={`${p.name}-${p.container ?? ''}`}>
                                    <TableCell className="pf-body whitespace-nowrap px-3 text-start font-bold"><Num>{p.name}</Num></TableCell>
                                    <TableCell className="pf-body px-3 text-start">{p.container ? <Chip><Num>{p.container}</Num></Chip> : <span className="text-muted-foreground">{DASH}</span>}</TableCell>
                                    <TableCell className="pf-body px-3 text-end"><Num>{formatPercent(p.avg_cpu, 1)}</Num></TableCell>
                                    <TableCell className="pf-body px-3 text-end"><Num>{formatPercent(p.max_cpu, 1)}</Num></TableCell>
                                    <TableCell className="pf-body whitespace-nowrap px-3 text-end"><Num>{formatBytes(p.max_rss)}</Num></TableCell>
                                </TableRow>
                            ))}
                        </TableBody>
                    </Table>
                )}
                <Help>فقط پرمصرف‌ترین پردازه‌های هر نمونه ثبت می‌شوند؛ پردازه‌ی کم‌مصرف ممکن است در این جدول نباشد.</Help>
            </SectionCard>
        </div>
    )
}
