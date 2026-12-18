import { useState } from 'react'
import { Pencil } from 'lucide-react'
import type { MonFleetServer } from '@/types'
import { Button } from '@/components/ui/button'
import { SectionCard } from '../profit/parts'
import { fa, faFactor } from '../profit/format'
import { quoteTime, renewalStatusLabel } from '@/lib/renewal-format'
import { RenewalDialog } from './RenewalDialog'

export function UpcomingRenewalsCard({ servers, onSaved }: { servers: MonFleetServer[]; onSaved: () => void }) {
    const [editing, setEditing] = useState<{ id: number; name: string } | null>(null)
    const upcoming = servers
        .filter((server) => server.renewal?.due_soon && server.renewal.days_until !== null && server.renewal.days_until >= 0)
        .sort((a, b) => (a.renewal?.next_renewal_date ?? '').localeCompare(b.renewal?.next_renewal_date ?? ''))
    return (
        <>
            <SectionCard title="تمدیدهای نزدیک" subtitle="تمدیدهای امروز تا سه روز آینده، بر اساس تاریخ میلادی تهران">
                {upcoming.length === 0 ? (
                    <p className="pf-body text-muted-foreground">تمدیدی در سه روز آینده برنامه‌ریزی نشده است.</p>
                ) : (
                    <ul className="divide-y divide-border">
                        {upcoming.map((server) => {
                            const r = server.renewal!
                            return (
                                <li key={server.id} className="flex flex-wrap items-start justify-between gap-3 py-3">
                                    <div className="space-y-1">
                                        <p className="font-bold">{server.name}</p>
                                        <p className="pf-body">
                                            <bdi>{r.next_renewal_date}</bdi> · {r.days_until === 0 ? 'امروز' : `تا ${fa(r.days_until ?? 0)} روز دیگر`}
                                        </p>
                                        <p className="pf-caption text-muted-foreground">
                                            {r.amount !== null && <><bdi>{faFactor(r.amount)} {r.currency}</bdi> · </>}
                                            {renewalStatusLabel[r.status]}
                                        </p>
                                        {r.rate_toman != null && <p className="pf-caption">نرخ ثبت‌شده: {faFactor(r.rate_toman)} تومان</p>}
                                        {r.cost_toman != null && <p className="pf-caption">هزینه ثبت‌شده: {fa(r.cost_toman)} تومان</p>}
                                        {r.quote_at && <p className="pf-caption text-muted-foreground">زمان نرخ: {quoteTime(r.quote_at)}</p>}
                                        {r.quote_fetched_at && <p className="pf-caption text-muted-foreground">زمان دریافت: {quoteTime(r.quote_fetched_at)}</p>}
                                    </div>
                                    <Button size="sm" variant="outline" className="gap-1" onClick={() => setEditing(server)}>
                                        <Pencil className="h-3.5 w-3.5" /> ویرایش
                                    </Button>
                                </li>
                            )
                        })}
                    </ul>
                )}
            </SectionCard>
            <RenewalDialog server={editing} onClose={() => setEditing(null)} onSaved={onSaved} />
        </>
    )
}
