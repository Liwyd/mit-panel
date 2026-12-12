import { useEffect, useRef, useState, type FormEvent } from 'react'
import { toast } from 'sonner'
import { Loader2 } from 'lucide-react'
import { monitoringAPI } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import type { MonCert } from '@/types'
import { Num } from '../profit/parts'
import { CommandStatusView, hasPendingCert, latestCommand, maxCommandId, type ServerCommands } from './commands'
import { Spinner } from './parts'

const REASON_MAX = 200

/**
 * «نادیده گرفتن»: a small confirm with an optional reason. Panel-side only: the
 * certificate stays on the server and keeps being scanned, it just stops
 * raising alerts and counting in the fleet figures until it is restored.
 */
export function IgnoreCertDialog({
    serverId,
    cert,
    onClose,
    onDone,
}: {
    serverId: number
    cert: MonCert | null
    onClose: () => void
    /** The certificate was ignored: refetch whatever shows the list. */
    onDone: () => void
}) {
    const [reason, setReason] = useState('')
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState<string | null>(null)

    const close = () => {
        if (busy) return
        setReason('')
        setError(null)
        onClose()
    }

    const submit = async (event: FormEvent) => {
        event.preventDefault()
        if (!cert) return
        setBusy(true)
        setError(null)
        try {
            await monitoringAPI.ignoreCert(serverId, cert.domain, reason)
            toast.success(`گواهی ${cert.domain} نادیده گرفته شد`)
            setReason('')
            onDone()
            onClose()
        } catch (err: unknown) {
            setError(err instanceof Error ? err.message : 'نادیده گرفتن انجام نشد')
        } finally {
            setBusy(false)
        }
    }

    return (
        <Dialog open={cert !== null} onOpenChange={(open) => !open && close()}>
            <DialogContent dir="rtl" lang="fa" className="profit-page max-w-md">
                <DialogHeader>
                    <DialogTitle className="text-start">نادیده گرفتن گواهی</DialogTitle>
                    <DialogDescription className="text-start">
                        برای <Num className="font-bold text-foreground">{cert?.domain}</Num> دیگر هشدار انقضا ثبت و ارسال نمی‌شود و در شمارش «گواهی نزدیک
                        انقضا» نمی‌آید. روی سرور هیچ تغییری ایجاد نمی‌شود و هر زمان از بخش «گواهی‌های نادیده‌گرفته‌شده» می‌توانید آن را بازگردانید.
                    </DialogDescription>
                </DialogHeader>
                <form onSubmit={(e) => void submit(e)} className="grid gap-4">
                    <div className="grid gap-1.5">
                        <label htmlFor="mon-ignore-reason" className="pf-body font-bold">
                            دلیل <span className="pf-caption font-normal text-muted-foreground">(اختیاری)</span>
                        </label>
                        <Input
                            id="mon-ignore-reason"
                            value={reason}
                            onChange={(e) => setReason(e.target.value)}
                            maxLength={REASON_MAX}
                            placeholder="مثلاً: سرور در حال خارج شدن از سرویس است"
                            autoComplete="off"
                            disabled={busy}
                        />
                    </div>
                    {error && (
                        <p role="alert" dir="auto" className="pf-body rounded-lg border border-destructive/40 bg-destructive/10 p-3 text-destructive">
                            {error}
                        </p>
                    )}
                    <div className="flex justify-end gap-3">
                        <Button type="button" variant="outline" onClick={close} disabled={busy}>
                            انصراف
                        </Button>
                        <Button type="submit" disabled={busy} className="gap-2">
                            {busy && <Loader2 className="h-4 w-4 animate-spin" />}
                            نادیده گرفتن
                        </Button>
                    </div>
                </form>
            </DialogContent>
        </Dialog>
    )
}

/**
 * «حذف از تمدید خودکار» (acme.sh certificates): explains what will and will not
 * happen, queues the command, then follows it exactly like the renew dialog
 * (same polling hook, same status view with output and error).
 */
export function RemoveRenewalDialog({
    serverId,
    cert,
    commands,
    onClose,
    onDone,
}: {
    serverId: number
    cert: MonCert | null
    commands: ServerCommands
    onClose: () => void
    /** The removal succeeded (the panel now ignores the certificate): refetch the list. */
    onDone: () => void
}) {
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState<string | null>(null)
    const [started, setStarted] = useState<{ domain: string; baseline: number } | null>(null)

    const followed =
        started && cert?.domain === started.domain
            ? latestCommand(commands.list.data, 'cert_remove', started.baseline, started.domain)
            : null
    const succeededId = followed?.status === 'ok' ? followed.id : null
    const onDoneRef = useRef(onDone)
    useEffect(() => {
        onDoneRef.current = onDone
    })
    // Once per finished command, however often the parent re-renders.
    useEffect(() => {
        if (succeededId !== null) onDoneRef.current()
    }, [succeededId])

    const submit = async () => {
        if (!cert) return
        setBusy(true)
        setError(null)
        try {
            let baseline = 0
            try {
                baseline = maxCommandId(await monitoringAPI.commands(serverId))
            } catch {
                baseline = 0
            }
            await monitoringAPI.removeCertRenewal(serverId, cert.domain)
            setStarted({ domain: cert.domain, baseline })
            commands.watch()
        } catch (err: unknown) {
            // 400 (upgrade the agent first / not an acme.sh certificate) and 409 (a job is running)
            // carry a readable message.
            setError(err instanceof Error ? err.message : 'درخواست حذف ثبت نشد')
        } finally {
            setBusy(false)
        }
    }

    const close = () => {
        setStarted(null)
        setError(null)
        onClose()
    }

    return (
        <Dialog open={cert !== null} onOpenChange={(open) => !open && !busy && close()}>
            <DialogContent dir="rtl" lang="fa" className="profit-page max-w-xl">
                <DialogHeader>
                    <DialogTitle className="text-start">حذف از تمدید خودکار</DialogTitle>
                    <DialogDescription className="text-start">
                        عامل همین سرور دستور <Num>acme.sh --remove</Num> را برای <Num className="font-bold text-foreground">{cert?.domain}</Num> اجرا می‌کند.
                        این کار حداکثر یک دقیقه طول می‌کشد و هر لحظه فقط یک کار گواهی روی هر سرور اجرا می‌شود.
                    </DialogDescription>
                </DialogHeader>

                {!started && (
                    <>
                        <ul className="pf-body list-disc space-y-1.5 ps-5">
                            <li>acme.sh دیگر این دامنه را تمدید نمی‌کند، حتی اگر به انقضا نزدیک شود.</li>
                            <li>فایل‌های گواهی و کلید روی سرور می‌مانند؛ هیچ فایلی حذف نمی‌شود و فقط فایل تنظیمات تمدید این دامنه کنار گذاشته می‌شود.</li>
                            <li>پس از موفقیت، پنل هم این گواهی را نادیده می‌گیرد و دیگر برایش هشدار انقضا نمی‌دهد. از بخش «گواهی‌های نادیده‌گرفته‌شده» می‌توان آن را بازگرداند.</li>
                        </ul>
                        <p className="pf-caption text-amber-700 dark:text-amber-300">
                            اگر وب‌سرور یا سرویسی هنوز از این گواهی استفاده می‌کند، پس از انقضا از کار می‌افتد؛ فقط وقتی ادامه دهید که دیگر به آن نیازی ندارید.
                        </p>
                        {error && (
                            <p role="alert" dir="auto" className="pf-body rounded-lg border border-destructive/40 bg-destructive/10 p-3 text-destructive">
                                {error}
                            </p>
                        )}
                        <div className="flex justify-end gap-3">
                            <Button variant="outline" onClick={close} disabled={busy}>
                                انصراف
                            </Button>
                            <Button
                                variant="destructive"
                                onClick={() => void submit()}
                                disabled={busy || hasPendingCert(commands.list.data)}
                                className="gap-2"
                            >
                                {busy && <Loader2 className="h-4 w-4 animate-spin" />}
                                حذف از تمدید خودکار
                            </Button>
                        </div>
                    </>
                )}

                {started && (
                    <>
                        {followed ? (
                            <CommandStatusView command={followed} gaveUp={commands.gaveUp} />
                        ) : (
                            <p className="pf-body flex items-center gap-2 text-muted-foreground">
                                <Spinner />
                                در حال ثبت درخواست…
                            </p>
                        )}
                        <div className="flex justify-end">
                            <Button variant="outline" onClick={close}>
                                بستن
                            </Button>
                        </div>
                    </>
                )}
            </DialogContent>
        </Dialog>
    )
}
