import { useCallback, useEffect, useState } from 'react'
import { Check, X } from 'lucide-react'
import { toast } from 'sonner'
import { resellerAPI } from '@/lib/api'
import { Button } from '@/components/ui/button'
import type { ResellerBotRequest } from '@/types'
import { Num, Quiet, SectionCard, SkeletonCard } from '../profit/parts'
import { fa } from '../profit/format'
import { faDate } from './format'
import { ConfirmDialog, failure } from './parts'

/**
 * Members' requests for a mit-seller bot. They wait here (and in the reseller's
 * bot) for the reseller; approving passes one on to the superadmin, rejecting
 * closes it and tells the member.
 */
export function BotRequestsSection({ nested = false }: { nested?: boolean }) {
    // Where an approved request goes next.
    const next = nested ? 'نماینده‌ی بالاتر' : 'پشتیبانی'
    const [requests, setRequests] = useState<ResellerBotRequest[] | null>(null)
    const [failed, setFailed] = useState<string | null>(null)
    const [busyId, setBusyId] = useState<number | null>(null)
    const [rejecting, setRejecting] = useState<ResellerBotRequest | null>(null)

    const load = useCallback(async () => {
        try {
            setRequests(await resellerAPI.botRequests())
            setFailed(null)
        } catch (err) {
            setFailed(failure(err, 'دریافت درخواست‌های ربات انجام نشد'))
        }
    }, [])

    useEffect(() => {
        load()
    }, [load])

    const decide = async (request: ResellerBotRequest, decision: 'approve' | 'reject') => {
        setBusyId(request.id)
        try {
            await resellerAPI.decideBotRequest(request.id, decision)
            toast.success(decision === 'approve' ? `درخواست برای ${next} فرستاده شد` : 'درخواست رد شد')
        } catch (err) {
            toast.error(failure(err, 'پاسخ به درخواست انجام نشد'))
        } finally {
            setBusyId(null)
            setRejecting(null)
            await load()
        }
    }

    // Nothing waiting and nothing wrong: the card stays out of the way.
    if (requests !== null && requests.length === 0 && !failed) return null

    return (
        <>
            <SectionCard
                title="درخواست‌های ربات فروش"
                subtitle={`ادمین‌هایتان برای ساخت ربات فروش درخواست داده‌اند. با تأیید شما درخواست به ${next} می‌رسد.`}
            >
                {requests === null && !failed && <SkeletonCard height="5rem" />}
                {failed && requests === null && (
                    <>
                        <Quiet>{failed}</Quiet>
                        <div className="flex justify-center">
                            <Button variant="outline" onClick={load}>
                                تلاش دوباره
                            </Button>
                        </div>
                    </>
                )}
                {requests !== null && (
                    <ul className="space-y-3">
                        {requests.map((request) => (
                            <li
                                key={request.id}
                                className="flex flex-col gap-3 rounded-xl border p-3.5 sm:flex-row sm:items-center sm:justify-between"
                            >
                                <div className="min-w-0 space-y-0.5">
                                    <div className="truncate text-sm font-bold">{request.name}</div>
                                    <div className="pf-caption text-muted-foreground">
                                        {request.members.length > 0 && (
                                            <>
                                                <bdi dir="ltr" className="font-mono">
                                                    {request.members.join('، ')}
                                                </bdi>
                                                {' · '}
                                            </>
                                        )}
                                        آیدی <Num>{fa(request.telegram_id)}</Num> · {faDate(request.created_at)}
                                    </div>
                                </div>
                                <div className="flex shrink-0 gap-2">
                                    <Button
                                        size="sm"
                                        className="gap-1.5"
                                        disabled={busyId === request.id}
                                        onClick={() => decide(request, 'approve')}
                                    >
                                        <Check className="h-4 w-4" />
                                        تأیید
                                    </Button>
                                    <Button
                                        size="sm"
                                        variant="outline"
                                        className="gap-1.5"
                                        disabled={busyId === request.id}
                                        onClick={() => setRejecting(request)}
                                    >
                                        <X className="h-4 w-4" />
                                        رد
                                    </Button>
                                </div>
                            </li>
                        ))}
                    </ul>
                )}
            </SectionCard>
            <ConfirmDialog
                open={rejecting !== null}
                destructive
                busy={rejecting !== null && busyId === rejecting.id}
                title="رد درخواست ربات"
                description={<>درخواست {rejecting?.name} رد شود؟ به خودش اطلاع داده می‌شود.</>}
                confirm="رد کن"
                onCancel={() => setRejecting(null)}
                onConfirm={() => rejecting && decide(rejecting, 'reject')}
            />
        </>
    )
}
