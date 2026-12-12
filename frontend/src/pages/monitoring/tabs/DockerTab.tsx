import { Info } from 'lucide-react'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { cn } from '@/lib/utils'
import { Num, SectionCard } from '../../profit/parts'
import { DASH, fnum, formatBytes, formatPercent } from '../format'
import { Banner, Chip, Empty, Rel } from '../parts'
import { StatusChips } from '../StatusChips'
import type { TabProps } from '../tabTypes'

type Tone = 'neutral' | 'good' | 'warn' | 'bad' | 'info'

const STATE_TONE: Record<string, Tone> = { running: 'good', exited: 'bad', dead: 'bad', restarting: 'warn', paused: 'warn', created: 'neutral' }
const HEALTH: Record<string, { tone: Tone; label: string }> = {
    healthy: { tone: 'good', label: 'سالم' },
    unhealthy: { tone: 'bad', label: 'ناسالم' },
    starting: { tone: 'warn', label: 'در حال راه‌اندازی' },
    none: { tone: 'neutral', label: 'بدون healthcheck' },
}

function head(labels: string[], startCols: number) {
    return (
        <TableHeader>
            <TableRow className="hover:bg-transparent">
                {labels.map((h, i) => (
                    <TableHead key={h} className={cn('pf-body whitespace-nowrap px-3 font-bold', i < startCols ? 'text-start' : 'text-end')}>{h}</TableHead>
                ))}
            </TableRow>
        </TableHeader>
    )
}

export function DockerTab({ detail }: TabProps) {
    const docker = detail.docker
    const containers = docker?.containers ?? []
    const live = detail.status === 'online'

    return (
        <div className="space-y-5 md:space-y-6">
            <SectionCard title="وضعیت اجزا">
                <StatusChips detail={detail} />
            </SectionCard>

            <SectionCard
                title="کانتینرها"
                subtitle={docker?.available ? `${fnum(containers.length)} کانتینر · ${fnum(docker.images ?? 0)} ایمیج · ${fnum(docker.volumes ?? 0)} ولوم` : undefined}
            >
                {!docker ? (
                    <Empty>هنوز اطلاعات Docker گزارش نشده است (هر ۶۰ ثانیه یک‌بار).</Empty>
                ) : !docker.available ? (
                    <Banner tone="info" icon={<Info className="h-4 w-4 shrink-0" />}>
                        Docker روی این سرور در دسترس نیست (سوکت پیدا نشد یا نصب نیست).
                    </Banner>
                ) : containers.length === 0 ? (
                    <Empty>کانتینری وجود ندارد.</Empty>
                ) : (
                    <Table>
                        {head(['کانتینر', 'ایمیج', 'وضعیت', 'سلامت', 'ری‌استارت', 'OOM', 'CPU', 'حافظه', 'حجم لاگ'], 4)}
                        <TableBody>
                            {containers.map((c) => {
                                const health = HEALTH[c.health ?? 'none'] ?? HEALTH.none
                                return (
                                    <TableRow key={c.id} className={cn(!live && 'opacity-70')}>
                                        <TableCell className="pf-body whitespace-nowrap px-3 text-start font-bold"><Num>{c.name}</Num></TableCell>
                                        <TableCell className="pf-body max-w-[12rem] truncate px-3 text-start text-muted-foreground" title={c.image ?? undefined}><Num>{c.image ?? DASH}</Num></TableCell>
                                        <TableCell className="pf-body px-3 text-start"><Chip tone={STATE_TONE[c.state] ?? 'neutral'} title={c.status ?? undefined}>{c.state}</Chip></TableCell>
                                        <TableCell className="pf-body px-3 text-start"><Chip tone={health.tone}>{health.label}</Chip></TableCell>
                                        <TableCell className={cn('pf-body px-3 text-end', (c.restart_count ?? 0) > 3 && 'font-bold text-amber-600 dark:text-amber-400')}><Num>{c.restart_count == null ? DASH : fnum(c.restart_count)}</Num></TableCell>
                                        <TableCell className="pf-body px-3 text-end">{c.oom_killed ? <Chip tone="bad">بله</Chip> : <span className="text-muted-foreground">خیر</span>}</TableCell>
                                        <TableCell className="pf-body px-3 text-end"><Num>{formatPercent(c.cpu_pct, 1)}</Num></TableCell>
                                        <TableCell className="pf-body whitespace-nowrap px-3 text-end"><Num>{formatBytes(c.mem)}</Num></TableCell>
                                        <TableCell className="pf-body whitespace-nowrap px-3 text-end"><Num>{formatBytes(c.log_bytes)}</Num></TableCell>
                                    </TableRow>
                                )
                            })}
                        </TableBody>
                    </Table>
                )}
            </SectionCard>

            <SectionCard title="سرویس‌های زیر نظر" subtitle="فهرست سرویس‌ها را در تب «تنظیمات» می‌توان تغییر داد">
                {detail.services.length === 0 ? (
                    <Empty>سرویسی برای پایش تعریف نشده یا هنوز وضعیتی گزارش نشده است.</Empty>
                ) : (
                    <Table>
                        {head(['سرویس', 'بارگذاری', 'وضعیت', 'ری‌استارت', 'از'], 3)}
                        <TableBody>
                            {detail.services.map((s) => {
                                const good = s.active === 'active'
                                const missing = s.load === 'not-found'
                                return (
                                    <TableRow key={s.name} className={cn(!live && 'opacity-70')}>
                                        <TableCell className="pf-body whitespace-nowrap px-3 text-start font-bold"><Num>{s.name}</Num></TableCell>
                                        <TableCell className="pf-body px-3 text-start">{missing ? <Chip tone="warn">یافت نشد</Chip> : <Num>{s.load ?? DASH}</Num>}</TableCell>
                                        <TableCell className="pf-body px-3 text-start">
                                            <Chip tone={good ? 'good' : s.active === 'failed' ? 'bad' : 'warn'}><Num>{s.active}{s.sub ? ` (${s.sub})` : ''}</Num></Chip>
                                        </TableCell>
                                        <TableCell className="pf-body px-3 text-end"><Num>{s.restarts == null ? DASH : fnum(s.restarts)}</Num></TableCell>
                                        <TableCell className="pf-body whitespace-nowrap px-3 text-end">{s.since ? <Rel ts={s.since} /> : DASH}</TableCell>
                                    </TableRow>
                                )
                            })}
                        </TableBody>
                    </Table>
                )}
            </SectionCard>

            <SectionCard title="بررسی‌های سفارشی" subtitle="اتصال TCP یا درخواست HTTP محلی که عامل هر ۶۰ ثانیه انجام می‌دهد">
                {detail.checks.length === 0 ? (
                    <Empty>بررسی‌ای تعریف نشده است.</Empty>
                ) : (
                    <Table>
                        {head(['شناسه', 'نتیجه', 'زمان پاسخ', 'خطا'], 2)}
                        <TableBody>
                            {detail.checks.map((c) => (
                                <TableRow key={c.id} className={cn(!live && 'opacity-70')}>
                                    <TableCell className="pf-body whitespace-nowrap px-3 text-start font-bold"><Num>{c.id}</Num></TableCell>
                                    <TableCell className="pf-body px-3 text-start"><Chip tone={c.ok ? 'good' : 'bad'}>{c.ok ? 'موفق' : 'ناموفق'}</Chip></TableCell>
                                    <TableCell className="pf-body px-3 text-end"><Num>{c.ms == null ? DASH : `${fnum(c.ms)} ms`}</Num></TableCell>
                                    <TableCell className="pf-body px-3 text-end text-destructive" dir="ltr"><span className="break-all">{c.error ?? ''}</span></TableCell>
                                </TableRow>
                            ))}
                        </TableBody>
                    </Table>
                )}
            </SectionCard>
        </div>
    )
}
