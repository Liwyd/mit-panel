import { useCallback, useRef, useState } from 'react'
import { toast } from 'sonner'
import { Loader2, RotateCcw } from 'lucide-react'
import { monitoringAPI, serverAPI } from '@/lib/api'
import { Button } from '@/components/ui/button'
import {
    AlertDialog,
    AlertDialogAction,
    AlertDialogCancel,
    AlertDialogContent,
    AlertDialogDescription,
    AlertDialogHeader,
    AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import type { MonCert, MonCommand, MonCommandStatus } from '@/types'
import { Num } from '../profit/parts'
import { dateTime, formatDuration, toMs } from './format'
import { useAsync, type AsyncResult } from './hooks'
import { Chip, Check, Spinner } from './parts'

const POLL_MS = 3000
/** Tracking a command stops after this long; the audit log still has it. */
const WATCH_MS = 6 * 60 * 1000

const FINAL: MonCommandStatus[] = ['ok', 'failed', 'rejected', 'expired']
export const isPending = (c: MonCommand) => c.status === 'pending' || c.status === 'delivered'

const STATUS_TEXT: Record<MonCommandStatus, string> = {
    pending: 'در صف؛ منتظر ارتباط بعدی عامل',
    delivered: 'به عامل رسید؛ در حال اجرا',
    ok: 'با موفقیت انجام شد',
    failed: 'ناموفق بود',
    rejected: 'عامل آن را رد کرد',
    expired: 'منقضی شد؛ عامل در ۱۵ دقیقه آن را برنداشت',
}

const STATUS_TONE: Record<MonCommandStatus, 'warn' | 'info' | 'good' | 'bad' | 'neutral'> = {
    pending: 'warn',
    delivered: 'info',
    ok: 'good',
    failed: 'bad',
    rejected: 'bad',
    expired: 'neutral',
}

/** A command of this type is queued or running. */
export function hasPending(list: MonCommand[] | null, type: string): boolean {
    return (list ?? []).some((c) => c.type === type && isPending(c))
}

/**
 * A renew or a remove is queued or running. The agent runs one acme.sh /
 * certbot job at a time, so the two block each other (the panel answers 409).
 */
export function hasPendingCert(list: MonCommand[] | null): boolean {
    return hasPending(list, 'cert_renew') || hasPending(list, 'cert_remove')
}

export interface ServerCommands {
    list: AsyncResult<MonCommand[]>
    /** Some command of this server is queued or running. */
    pending: boolean
    /** Polling stopped after six minutes while something was still unfinished. */
    gaveUp: boolean
    /** Start following commands every 3 s (after queueing one). */
    watch: () => void
}

/**
 * The audit log of one server, polled every 3 s only while a command is
 * unfinished (max 6 minutes) and the page is visible; otherwise it is read
 * once. The same list answers "is a renew pending?" and "how did it end?".
 */
export function useServerCommands(serverId: number, enabled = true): ServerCommands {
    const deadline = useRef(0)
    const [fast, setFast] = useState(false)
    const [gaveUp, setGaveUp] = useState(false)
    const [live, setLive] = useState(false)

    const fetcher = useCallback(async () => {
        const list = await monitoringAPI.commands(serverId)
        const open = list.some(isPending)
        if (open && deadline.current === 0) deadline.current = Date.now() + WATCH_MS
        const within = Date.now() < deadline.current
        setLive(open)
        setFast(open && within)
        setGaveUp(open && deadline.current !== 0 && !within)
        if (!open) deadline.current = 0
        return list
    }, [serverId])

    const list = useAsync(fetcher, `commands:${serverId}`, { intervalMs: fast ? POLL_MS : null, enabled })
    const reload = list.reload
    const watch = useCallback(() => {
        deadline.current = Date.now() + WATCH_MS
        setGaveUp(false)
        setFast(true)
        reload()
    }, [reload])

    return { list, pending: live, gaveUp, watch }
}

/** The newest command of a type (optionally for one domain) newer than `after`. */
export function latestCommand(
    list: MonCommand[] | null,
    type: string,
    after = 0,
    domain?: string
): MonCommand | null {
    let best: MonCommand | null = null
    for (const command of list ?? []) {
        if (command.type !== type || command.id <= after) continue
        if (domain && (command.args as { domain?: string } | null | undefined)?.domain !== domain) continue
        if (!best || command.id > best.id) best = command
    }
    return best
}

export function maxCommandId(list: MonCommand[] | null): number {
    return (list ?? []).reduce((max, c) => Math.max(max, c.id), 0)
}

/** Status, timing, error and (scrollable) output of one command. */
export function CommandStatusView({ command, gaveUp }: { command: MonCommand; gaveUp?: boolean }) {
    const final = FINAL.includes(command.status)
    const started = toMs(command.requested_at)
    const finished = toMs(command.finished_at)
    return (
        <div className="space-y-3" aria-live="polite">
            <div className="flex flex-wrap items-center gap-2">
                <Chip tone={STATUS_TONE[command.status]}>
                    {!final && <Spinner className="h-3 w-3" />}
                    {STATUS_TEXT[command.status]}
                </Chip>
                {started !== null && finished !== null && (
                    <span className="pf-caption text-muted-foreground">مدت: {formatDuration((finished - started) / 1000)}</span>
                )}
                {command.exit_code !== null && command.exit_code !== undefined && (
                    <span className="pf-caption text-muted-foreground">
                        کد خروج: <Num>{command.exit_code}</Num>
                    </span>
                )}
            </div>
            <p className="pf-caption text-muted-foreground">
                درخواست: {dateTime(command.requested_at)}
                {command.requested_by ? ` · توسط ${command.requested_by}` : ''}
                {command.finished_at ? ` · پایان: ${dateTime(command.finished_at)}` : ''}
            </p>
            {gaveUp && !final && (
                <p className="pf-caption text-amber-700 dark:text-amber-300">
                    پیگیری خودکار پس از ۶ دقیقه متوقف شد؛ وضعیت را بعداً دوباره بررسی کنید.
                </p>
            )}
            {command.error && (
                <div role="alert" className="rounded-lg border border-destructive/40 bg-destructive/10 p-3">
                    <p className="pf-caption mb-1 font-bold text-destructive">خطا</p>
                    <p className="pf-body whitespace-pre-wrap break-words text-destructive" dir="ltr">
                        {command.error}
                    </p>
                </div>
            )}
            {command.output ? (
                <div>
                    <p className="pf-caption mb-1 text-muted-foreground">خروجی (آخرین ۸ کیلوبایت، با حذف رمزها)</p>
                    <pre
                        dir="ltr"
                        className="max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-border bg-muted/50 p-3 text-start font-mono text-xs leading-relaxed"
                    >
                        {command.output}
                    </pre>
                </div>
            ) : (
                final && <p className="pf-caption text-muted-foreground">خروجی‌ای گزارش نشد.</p>
            )}
        </div>
    )
}

/** The reboot button, its confirmation and the status of the command it queues. */
export function RebootControl({ serverId, serverName }: { serverId: number; serverName: string }) {
    const commands = useServerCommands(serverId)
    const [confirm, setConfirm] = useState(false)
    const [busy, setBusy] = useState(false)
    const [baseline, setBaseline] = useState<number | null>(null)

    const current = latestCommand(commands.list.data, 'reboot', baseline ?? 0)
    const shown = current && (baseline !== null || isPending(current)) ? current : null

    const reboot = async () => {
        setBusy(true)
        try {
            // Whatever is already in the log is not "this" reboot.
            let before = 0
            try {
                before = maxCommandId(await monitoringAPI.commands(serverId))
            } catch {
                before = 0
            }
            await serverAPI.rebootServer(serverId)
            setBaseline(before)
            setConfirm(false)
            toast.success(`درخواست ری‌استارت ${serverName} در صف قرار گرفت`)
            commands.watch()
        } catch (err: unknown) {
            console.error('Failed to queue reboot:', err)
            toast.error(err instanceof Error ? err.message : 'Failed to queue reboot')
        } finally {
            setBusy(false)
        }
    }

    return (
        <div className="space-y-3">
            <Button variant="outline" onClick={() => setConfirm(true)} disabled={busy || hasPending(commands.list.data, 'reboot')} className="gap-2">
                {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <RotateCcw className="h-4 w-4" />}
                ری‌استارت سرور
            </Button>
            {shown && <CommandStatusView command={shown} gaveUp={commands.gaveUp} />}

            <AlertDialog open={confirm} onOpenChange={(open) => !open && !busy && setConfirm(false)}>
                <AlertDialogContent>
                    <AlertDialogHeader>
                        <AlertDialogTitle>Reboot this server?</AlertDialogTitle>
                        <AlertDialogDescription>
                            It will restart as soon as its agent picks up the request, usually within a few seconds. Any active connections on it will drop.
                        </AlertDialogDescription>
                    </AlertDialogHeader>
                    <div className="flex justify-end gap-3">
                        <AlertDialogCancel disabled={busy}>Cancel</AlertDialogCancel>
                        <AlertDialogAction
                            onClick={(e) => {
                                e.preventDefault()
                                void reboot()
                            }}
                            disabled={busy}
                            className="bg-destructive"
                        >
                            Reboot
                        </AlertDialogAction>
                    </div>
                </AlertDialogContent>
            </AlertDialog>
        </div>
    )
}

/**
 * Confirm a renewal (with the optional «تمدید اجباری»), queue it, then follow
 * the command live until it ends: output in a scrollable block, the error shown.
 */
export function RenewDialog({
    serverId,
    cert,
    commands,
    onClose,
}: {
    serverId: number
    cert: MonCert | null
    commands: ServerCommands
    onClose: () => void
}) {
    const [force, setForce] = useState(false)
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState<string | null>(null)
    const [started, setStarted] = useState<{ domain: string; baseline: number } | null>(null)

    const followed =
        started && cert?.domain === started.domain
            ? latestCommand(commands.list.data, 'cert_renew', started.baseline, started.domain)
            : null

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
            await monitoringAPI.renewCert(serverId, cert.domain, force)
            setStarted({ domain: cert.domain, baseline })
            commands.watch()
        } catch (err: unknown) {
            setError(err instanceof Error ? err.message : 'درخواست تمدید ثبت نشد')
        } finally {
            setBusy(false)
        }
    }

    const close = () => {
        setStarted(null)
        setForce(false)
        setError(null)
        onClose()
    }

    return (
        <Dialog open={cert !== null} onOpenChange={(open) => !open && close()}>
            <DialogContent dir="rtl" lang="fa" className="profit-page max-w-xl">
                <DialogHeader>
                    <DialogTitle className="text-start">تمدید گواهی</DialogTitle>
                    <DialogDescription className="text-start">
                        <Num className="font-bold text-foreground">{cert?.domain}</Num> از طریق عامل همین سرور و با ابزار{' '}
                        <Num>{cert?.source}</Num> تمدید می‌شود. تمدید حداکثر ۵ دقیقه طول می‌کشد و هر لحظه فقط یک تمدید روی هر سرور اجرا می‌شود.
                    </DialogDescription>
                </DialogHeader>

                {!started && (
                    <>
                        <label className="flex cursor-pointer items-start gap-3 rounded-lg border border-border p-3">
                            <Check checked={force} onChange={setForce} label="تمدید اجباری" />
                            <span>
                                <span className="pf-body block font-bold">تمدید اجباری</span>
                                <span className="pf-caption text-muted-foreground">
                                    حتی اگر هنوز زمان تمدید نرسیده باشد، گواهی دوباره صادر می‌شود. صدور مکرر ممکن است به سقف
                                    درخواست‌های مرجع صدور گواهی بخورد؛ فقط در صورت نیاز فعال کنید.
                                </span>
                            </span>
                        </label>
                        {error && (
                            <p role="alert" className="pf-body rounded-lg border border-destructive/40 bg-destructive/10 p-3 text-destructive">
                                {error}
                            </p>
                        )}
                        <div className="flex justify-end gap-3">
                            <Button variant="outline" onClick={close} disabled={busy}>
                                انصراف
                            </Button>
                            <Button onClick={() => void submit()} disabled={busy || hasPendingCert(commands.list.data)} className="gap-2">
                                {busy && <Loader2 className="h-4 w-4 animate-spin" />}
                                {force ? 'تمدید اجباری' : 'تمدید'}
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

