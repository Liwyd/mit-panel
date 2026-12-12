import { useMemo, useState } from 'react'
import { ChevronDown, ChevronUp } from 'lucide-react'
import { monitoringAPI } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Num, SectionCard } from '../profit/parts'
import { fnum, jalaliDate } from './format'
import { useAsync, useNow } from './hooks'
import { SLOW_POLL_MS } from './meta'
import { certTone, daysLeft, daysText } from './certs'
import { Chip, Empty, ErrorState } from './parts'

const COMPACT = 5

/** Every certificate on every server, soonest expiry first. */
export function CertsCard({ onOpenServer }: { onOpenServer: (serverId: number) => void }) {
    const certs = useAsync(() => monitoringAPI.certs(), 'certs', { intervalMs: SLOW_POLL_MS * 5, keepPrevious: true })
    const [all, setAll] = useState(false)
    const now = useNow()

    // Certificates the superadmin ignored are managed on the server's own tab and left out here.
    const rows = useMemo(
        () =>
            (certs.data ?? [])
                .filter((cert) => !cert.ignored)
                .map((cert) => ({ cert, days: daysLeft(cert, now) }))
                .sort((a, b) => (a.days ?? Infinity) - (b.days ?? Infinity)),
        [certs.data, now]
    )
    const ignoredCount = (certs.data ?? []).filter((cert) => cert.ignored).length
    const shown = all ? rows : rows.slice(0, COMPACT)

    return (
        <SectionCard
            title="گواهی‌ها"
            subtitle={
                certs.data
                    ? `${fnum(rows.length)} گواهی روی همه‌ی سرورها${ignoredCount > 0 ? ` · ${fnum(ignoredCount)} نادیده‌گرفته‌شده` : ''}`
                    : undefined
            }
        >
            {certs.loading ? (
                <div className="space-y-2" aria-busy="true">
                    {Array.from({ length: 3 }, (_, i) => (
                        <div key={i} className="h-10 animate-pulse rounded-lg bg-muted" />
                    ))}
                </div>
            ) : certs.error && !certs.data ? (
                <ErrorState message={certs.error} onRetry={certs.reload} compact />
            ) : rows.length === 0 ? (
                <Empty>گواهی‌ای روی سرورها پیدا نشده است.</Empty>
            ) : (
                <>
                    <ul className="divide-y divide-border">
                        {shown.map(({ cert, days }) => (
                            <li key={`${cert.server_id}-${cert.domain}-${cert.path ?? ''}`}>
                                <button
                                    type="button"
                                    disabled={cert.server_id === undefined}
                                    onClick={() => cert.server_id !== undefined && onOpenServer(cert.server_id)}
                                    className="flex w-full flex-wrap items-center justify-between gap-x-4 gap-y-1 py-2.5 text-start hover:bg-muted/30 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                                >
                                    <span className="min-w-0">
                                        <Num className="pf-body block truncate font-bold">{cert.domain}</Num>
                                        <span className="pf-caption text-muted-foreground">
                                            {cert.server_name ?? '—'} · انقضا {jalaliDate(cert.not_after)}
                                        </span>
                                    </span>
                                    <Chip tone={certTone(days)}>{daysText(days)}</Chip>
                                </button>
                            </li>
                        ))}
                    </ul>
                    {rows.length > COMPACT && (
                        <div className="mt-2 flex justify-center">
                            <Button variant="ghost" size="sm" onClick={() => setAll((v) => !v)} className="gap-1.5">
                                {all ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
                                {all ? 'کمتر' : `همه‌ی گواهی‌ها (${fnum(rows.length)})`}
                            </Button>
                        </div>
                    )}
                </>
            )}
        </SectionCard>
    )
}
