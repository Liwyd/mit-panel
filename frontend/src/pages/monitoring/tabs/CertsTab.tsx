import { useMemo, useState } from 'react'
import { toast } from 'sonner'
import { Ban, ChevronDown, ChevronUp, EyeOff, Loader2, RefreshCw, Undo2 } from 'lucide-react'
import { monitoringAPI } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { cn } from '@/lib/utils'
import type { MonCert } from '@/types'
import { Num, SectionCard } from '../../profit/parts'
import { IgnoreCertDialog, RemoveRenewalDialog } from '../certActions'
import { certTone, daysLeft, daysText, ignoredByText, ignoredReasonText, SOURCE_LABELS } from '../certs'
import { CommandStatusView, hasPendingCert, latestCommand, RenewDialog, useServerCommands } from '../commands'
import { DASH, dateTime, fnum, gregorianDate, jalaliDate } from '../format'
import { useNow } from '../hooks'
import { Chip, Empty, Help } from '../parts'
import type { TabProps } from '../tabTypes'

export function CertsTab({ detail, onChanged }: TabProps) {
    const now = useNow()
    const commands = useServerCommands(detail.id)
    const [renewing, setRenewing] = useState<MonCert | null>(null)
    const [removing, setRemoving] = useState<MonCert | null>(null)
    const [ignoring, setIgnoring] = useState<MonCert | null>(null)
    const [showIgnored, setShowIgnored] = useState(false)
    const [restoring, setRestoring] = useState<string | null>(null)
    // A renew and a remove block each other: the agent runs one certificate job at a time.
    const certPending = hasPendingCert(commands.list.data)

    const { rows, ignoredRows } = useMemo(() => {
        const all = detail.certs
            .map((cert) => ({ cert, days: daysLeft(cert, now) }))
            .sort((a, b) => (a.days ?? Infinity) - (b.days ?? Infinity))
        return { rows: all.filter((r) => !r.cert.ignored), ignoredRows: all.filter((r) => r.cert.ignored) }
    }, [detail.certs, now])
    const last = latestCommand(commands.list.data, 'cert_renew')
    const lastRemoval = latestCommand(commands.list.data, 'cert_remove')

    const restore = async (cert: MonCert) => {
        setRestoring(cert.domain)
        try {
            await monitoringAPI.unignoreCert(detail.id, cert.domain)
            toast.success(`گواهی ${cert.domain} دوباره زیر نظر گرفته شد`)
            onChanged()
        } catch (err: unknown) {
            toast.error(err instanceof Error ? err.message : 'بازگرداندن انجام نشد')
        } finally {
            setRestoring(null)
        }
    }

    return (
        <div className="space-y-5 md:space-y-6">
            <SectionCard
                title="گواهی‌های TLS"
                subtitle="هر گواهی‌ای که عامل روی این سرور پیدا کرده (acme.sh، certbot یا فایل‌های تنظیم‌شده)"
            >
                {rows.length === 0 ? (
                    <Empty>
                        {ignoredRows.length > 0
                            ? 'همه‌ی گواهی‌های این سرور نادیده گرفته شده‌اند.'
                            : 'گواهی‌ای روی این سرور پیدا نشد. مسیر فایل‌های سفارشی را می‌توان در تب «تنظیمات» اضافه کرد.'}
                    </Empty>
                ) : (
                    <Table>
                        <TableHeader>
                            <TableRow className="hover:bg-transparent">
                                {['دامنه', 'منبع', 'صادرکننده', 'باقی‌مانده', 'تاریخ انقضا', 'تمدید خودکار', ''].map((h, i) => (
                                    <TableHead key={`${h}-${i}`} className={cn('pf-body whitespace-nowrap px-3 font-bold', i < 3 ? 'text-start' : 'text-end')}>{h}</TableHead>
                                ))}
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {rows.map(({ cert, days }) => (
                                <TableRow key={`${cert.domain}-${cert.path ?? ''}`}>
                                    <TableCell className="pf-body px-3 text-start font-bold">
                                        <Num>{cert.domain}</Num>
                                        {cert.sans && cert.sans.length > 1 && (
                                            <span className="pf-caption ms-1 text-muted-foreground" title={cert.sans.join('، ')}>
                                                +<Num>{cert.sans.length - 1}</Num> دامنه
                                            </span>
                                        )}
                                    </TableCell>
                                    <TableCell className="pf-body whitespace-nowrap px-3 text-start"><Chip>{SOURCE_LABELS[cert.source] ?? cert.source}</Chip></TableCell>
                                    <TableCell className="pf-body whitespace-nowrap px-3 text-start"><Num>{cert.issuer ?? DASH}</Num></TableCell>
                                    <TableCell className="pf-body whitespace-nowrap px-3 text-end"><Chip tone={certTone(days)}>{daysText(days)}</Chip></TableCell>
                                    <TableCell className="pf-body whitespace-nowrap px-3 text-end">
                                        <span className="block">{jalaliDate(cert.not_after)}</span>
                                        <Num className="pf-caption block text-muted-foreground">{gregorianDate(cert.not_after)}</Num>
                                    </TableCell>
                                    <TableCell className="pf-body px-3 text-end">{cert.auto_renew ? <Chip tone="good">فعال</Chip> : <Chip tone="warn">غیرفعال</Chip>}</TableCell>
                                    <TableCell className="px-3 text-end">
                                        <div className="flex flex-wrap justify-end gap-2">
                                            {cert.renewable && (
                                                <Button
                                                    size="sm"
                                                    variant="outline"
                                                    className="gap-1.5"
                                                    disabled={certPending}
                                                    title={certPending ? 'یک تمدید یا حذف گواهی روی این سرور در جریان است' : undefined}
                                                    onClick={() => setRenewing(cert)}
                                                >
                                                    <RefreshCw className={cn('h-3.5 w-3.5', certPending && 'animate-spin')} />
                                                    تمدید
                                                </Button>
                                            )}
                                            {cert.source === 'acme.sh' && cert.renewable && (
                                                <Button
                                                    size="sm"
                                                    variant="outline"
                                                    className="gap-1.5"
                                                    disabled={certPending}
                                                    title={certPending ? 'یک تمدید یا حذف گواهی روی این سرور در جریان است' : undefined}
                                                    onClick={() => setRemoving(cert)}
                                                >
                                                    <Ban className="h-3.5 w-3.5" />
                                                    حذف از تمدید خودکار
                                                </Button>
                                            )}
                                            <Button size="sm" variant="ghost" className="gap-1.5" onClick={() => setIgnoring(cert)}>
                                                <EyeOff className="h-3.5 w-3.5" />
                                                نادیده گرفتن
                                            </Button>
                                        </div>
                                    </TableCell>
                                </TableRow>
                            ))}
                        </TableBody>
                    </Table>
                )}
                <Help>
                    کمتر از ۱۴ روز مانده «هشدار» و کمتر از ۵ روز یا منقضی «بحرانی» است. دکمه‌ی تمدید فقط برای گواهی‌هایی است که با acme.sh یا certbot صادر شده‌اند؛ گواهی
                    فایل‌محور را باید دستی تعویض کرد. «نادیده گرفتن» فقط در پنل اعمال می‌شود (هشدار و شمارش گواهی‌های نزدیک انقضا)؛ «حذف از تمدید خودکار» برای
                    گواهی‌های acme.sh است و علاوه بر آن، acme.sh را از تمدید این دامنه بازمی‌دارد.
                </Help>
            </SectionCard>

            {ignoredRows.length > 0 && (
                <Card className="min-w-0 p-5 sm:p-6">
                    <button
                        type="button"
                        aria-expanded={showIgnored}
                        aria-controls="mon-ignored-certs"
                        onClick={() => setShowIgnored((v) => !v)}
                        className="flex w-full items-center justify-between gap-3 rounded-md text-start focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    >
                        <span className="min-w-0">
                            <span className="block text-base font-black leading-snug">
                                گواهی‌های نادیده‌گرفته‌شده (<Num>{fnum(ignoredRows.length)}</Num>)
                            </span>
                            <span className="pf-caption block text-muted-foreground">برای این گواهی‌ها هشداری ثبت نمی‌شود و در شمارش‌ها نمی‌آیند.</span>
                        </span>
                        {showIgnored ? <ChevronUp className="h-5 w-5 shrink-0" /> : <ChevronDown className="h-5 w-5 shrink-0" />}
                    </button>
                    {showIgnored && (
                        <div id="mon-ignored-certs" className="mt-4 opacity-75">
                            <Table>
                                <TableHeader>
                                    <TableRow className="hover:bg-transparent">
                                        {['دامنه', 'منبع', 'باقی‌مانده', 'نادیده‌گرفته‌شده توسط', 'زمان', 'دلیل', ''].map((h, i) => (
                                            <TableHead key={`${h}-${i}`} className="pf-body whitespace-nowrap px-3 text-start font-bold">
                                                {h}
                                            </TableHead>
                                        ))}
                                    </TableRow>
                                </TableHeader>
                                <TableBody>
                                    {ignoredRows.map(({ cert, days }) => (
                                        <TableRow key={`${cert.domain}-${cert.path ?? ''}`} className="text-muted-foreground">
                                            <TableCell className="pf-body px-3 text-start font-bold">
                                                <Num>{cert.domain}</Num>
                                            </TableCell>
                                            <TableCell className="pf-body whitespace-nowrap px-3 text-start">
                                                <Chip>{SOURCE_LABELS[cert.source] ?? cert.source}</Chip>
                                            </TableCell>
                                            <TableCell className="pf-body whitespace-nowrap px-3 text-start">{daysText(days)}</TableCell>
                                            <TableCell className="pf-body px-3 text-start">{ignoredByText(cert.ignored_by)}</TableCell>
                                            <TableCell className="pf-body whitespace-nowrap px-3 text-start">{dateTime(cert.ignored_at)}</TableCell>
                                            <TableCell className="pf-body px-3 text-start">{ignoredReasonText(cert.ignored_reason)}</TableCell>
                                            <TableCell className="px-3 text-end">
                                                <Button
                                                    size="sm"
                                                    variant="outline"
                                                    className="gap-1.5"
                                                    disabled={restoring === cert.domain}
                                                    onClick={() => void restore(cert)}
                                                >
                                                    {restoring === cert.domain ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Undo2 className="h-3.5 w-3.5" />}
                                                    بازگرداندن
                                                </Button>
                                            </TableCell>
                                        </TableRow>
                                    ))}
                                </TableBody>
                            </Table>
                        </div>
                    )}
                </Card>
            )}

            {last && (
                <SectionCard title="آخرین درخواست تمدید" subtitle={(last.args as { domain?: string } | null | undefined)?.domain}>
                    <CommandStatusView command={last} gaveUp={commands.gaveUp} />
                </SectionCard>
            )}

            {lastRemoval && (
                <SectionCard title="آخرین درخواست حذف از تمدید خودکار" subtitle={(lastRemoval.args as { domain?: string } | null | undefined)?.domain}>
                    <CommandStatusView command={lastRemoval} gaveUp={commands.gaveUp} />
                </SectionCard>
            )}

            <RenewDialog serverId={detail.id} cert={renewing} commands={commands} onClose={() => setRenewing(null)} />
            <RemoveRenewalDialog serverId={detail.id} cert={removing} commands={commands} onClose={() => setRemoving(null)} onDone={onChanged} />
            <IgnoreCertDialog serverId={detail.id} cert={ignoring} onClose={() => setIgnoring(null)} onDone={onChanged} />
        </div>
    )
}
