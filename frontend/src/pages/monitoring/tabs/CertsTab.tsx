import { useMemo, useState } from 'react'
import { RefreshCw } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { cn } from '@/lib/utils'
import type { MonCert } from '@/types'
import { Num, SectionCard } from '../../profit/parts'
import { certTone, daysLeft, daysText, SOURCE_LABELS } from '../certs'
import { CommandStatusView, hasPending, latestCommand, RenewDialog, useServerCommands } from '../commands'
import { DASH, gregorianDate, jalaliDate } from '../format'
import { useNow } from '../hooks'
import { Chip, Empty, Help } from '../parts'
import type { TabProps } from '../tabTypes'

export function CertsTab({ detail }: TabProps) {
    const now = useNow()
    const commands = useServerCommands(detail.id)
    const [renewing, setRenewing] = useState<MonCert | null>(null)
    const renewPending = hasPending(commands.list.data, 'cert_renew')

    const rows = useMemo(
        () =>
            detail.certs
                .map((cert) => ({ cert, days: daysLeft(cert, now) }))
                .sort((a, b) => (a.days ?? Infinity) - (b.days ?? Infinity)),
        [detail.certs, now]
    )
    const last = latestCommand(commands.list.data, 'cert_renew')

    return (
        <div className="space-y-5 md:space-y-6">
            <SectionCard
                title="گواهی‌های TLS"
                subtitle="هر گواهی‌ای که عامل روی این سرور پیدا کرده (acme.sh، certbot یا فایل‌های تنظیم‌شده)"
            >
                {rows.length === 0 ? (
                    <Empty>گواهی‌ای روی این سرور پیدا نشد. مسیر فایل‌های سفارشی را می‌توان در تب «تنظیمات» اضافه کرد.</Empty>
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
                                        {cert.renewable && (
                                            <Button
                                                size="sm"
                                                variant="outline"
                                                className="gap-1.5"
                                                disabled={renewPending}
                                                title={renewPending ? 'یک تمدید روی این سرور در جریان است' : undefined}
                                                onClick={() => setRenewing(cert)}
                                            >
                                                <RefreshCw className={cn('h-3.5 w-3.5', renewPending && 'animate-spin')} />
                                                تمدید
                                            </Button>
                                        )}
                                    </TableCell>
                                </TableRow>
                            ))}
                        </TableBody>
                    </Table>
                )}
                <Help>
                    کمتر از ۱۴ روز مانده «هشدار» و کمتر از ۵ روز یا منقضی «بحرانی» است. دکمه‌ی تمدید فقط برای گواهی‌هایی است که با acme.sh یا certbot صادر شده‌اند؛ گواهی
                    فایل‌محور را باید دستی تعویض کرد.
                </Help>
            </SectionCard>

            {last && (
                <SectionCard title="آخرین درخواست تمدید" subtitle={(last.args as { domain?: string } | null | undefined)?.domain}>
                    <CommandStatusView command={last} gaveUp={commands.gaveUp} />
                </SectionCard>
            )}

            <RenewDialog serverId={detail.id} cert={renewing} commands={commands} onClose={() => setRenewing(null)} />
        </div>
    )
}
