import { useEffect, useState, type ReactNode } from 'react'
import { Check, Copy } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import {
    AlertDialog,
    AlertDialogAction,
    AlertDialogCancel,
    AlertDialogContent,
    AlertDialogDescription,
    AlertDialogFooter,
    AlertDialogHeader,
    AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { cn } from '@/lib/utils'
import { getUsername } from '@/lib/auth'
import { applyResellerMe } from '@/lib/brand'
import { copyText, gbOf } from './format'

/** The message to show for a failed call. A server that no longer knows the caller as a reseller sends the store a "not a reseller", which the route guard turns into a redirect. */
export function failure(err: unknown, fallback: string): string {
    const e = err as { message?: string; response?: { status?: number; data?: { detail?: string } } }
    if (e?.response?.status === 403 && e.response.data?.detail === 'Reseller access required') {
        applyResellerMe(getUsername() ?? '', null)
    }
    return e?.message || fallback
}

/** `failure`, saying how much is missing when the balance to hand out is too small. */
export function volumeFailure(err: unknown, fallback: string): { message: string; insufficient: boolean } {
    const data = (err as { response?: { data?: { code?: string; missing_bytes?: number } } })?.response?.data
    if (data?.code !== 'insufficient') return { message: failure(err, fallback), insufficient: false }
    // Rounded up, so a few missing bytes never read as «۰ گیگ».
    const step = 1024 ** 3 / 100
    const missing = data.missing_bytes && data.missing_bytes > 0 ? Math.ceil(data.missing_bytes / step) * step : 0
    return {
        message: `حجم قابل واگذاری شما کافی نیست${missing ? `؛ ${gbOf(missing)} گیگ کم دارید` : ''}.`,
        insufficient: true,
    }
}

/** Which panels a new (or edited) reseller may create admins on. */
export function PanelChoice({
    panels,
    value,
    onChange,
}: {
    panels: string[]
    value: string[]
    onChange: (panels: string[]) => void
}) {
    return (
        <fieldset className="space-y-2">
            <legend className="mb-2 text-sm font-bold">پنل‌های مجاز برای ساخت ادمین</legend>
            {panels.length === 0 && <p className="text-sm text-muted-foreground">پنلی برای انتخاب وجود ندارد.</p>}
            <div className="max-h-48 space-y-1.5 overflow-y-auto">
                {panels.map((name) => (
                    <label key={name} className="flex cursor-pointer items-center gap-2.5 rounded-lg border px-3 py-2 text-sm">
                        <input
                            type="checkbox"
                            className="h-4 w-4 shrink-0 accent-primary"
                            checked={value.includes(name)}
                            onChange={(e) => onChange(e.target.checked ? [...value, name] : value.filter((v) => v !== name))}
                        />
                        <span dir="auto" className="min-w-0 truncate">
                            {name}
                        </span>
                    </label>
                ))}
            </div>
        </fieldset>
    )
}

const TONES = {
    ok: 'border-transparent bg-emerald-500/10 text-emerald-700 dark:text-emerald-400',
    warn: 'border-transparent bg-amber-500/15 text-amber-700 dark:text-amber-400',
    bad: 'border-transparent bg-destructive/10 text-destructive',
    info: 'border-transparent bg-sky-500/10 text-sky-700 dark:text-sky-400',
    muted: 'border-border bg-transparent text-muted-foreground',
} as const

export type Tone = keyof typeof TONES

/** A small status pill; the colour carries the state and the words repeat it. */
export function Chip({ tone, children, title }: { tone: Tone; children: ReactNode; title?: string }) {
    return (
        <span
            title={title}
            className={cn(
                'inline-flex items-center whitespace-nowrap rounded-full border px-2.5 py-0.5 text-xs font-bold',
                TONES[tone]
            )}
        >
            {children}
        </span>
    )
}

/** A square icon button that copies `value` and says so for a moment. */
export function CopyButton({ value, label = 'کپی', className }: { value: string; label?: string; className?: string }) {
    const [done, setDone] = useState(false)
    useEffect(() => {
        if (!done) return
        const timer = window.setTimeout(() => setDone(false), 1500)
        return () => window.clearTimeout(timer)
    }, [done])
    return (
        <Button
            type="button"
            variant="outline"
            size="icon"
            className={cn('h-10 w-10 shrink-0', className)}
            aria-label={label}
            title={label}
            onClick={async () => {
                if (await copyText(value)) setDone(true)
                else toast.error('کپی انجام نشد؛ متن را دستی انتخاب کنید')
            }}
        >
            {done ? <Check className="h-4 w-4 text-emerald-600" /> : <Copy className="h-4 w-4" />}
        </Button>
    )
}

/** A confirm step for the actions that cut a member off. */
export function ConfirmDialog({
    open,
    title,
    description,
    confirm,
    destructive,
    busy,
    onConfirm,
    onCancel,
}: {
    open: boolean
    title: string
    description: ReactNode
    confirm: string
    destructive?: boolean
    busy?: boolean
    onConfirm: () => void
    onCancel: () => void
}) {
    return (
        <AlertDialog open={open} onOpenChange={(next) => !next && !busy && onCancel()}>
            <AlertDialogContent dir="rtl" lang="fa" className="profit-page">
                <AlertDialogHeader className="text-start sm:text-start">
                    <AlertDialogTitle className="tracking-normal">{title}</AlertDialogTitle>
                    <AlertDialogDescription className="pf-body">{description}</AlertDialogDescription>
                </AlertDialogHeader>
                <AlertDialogFooter className="gap-2 sm:justify-start sm:space-x-0">
                    <AlertDialogAction
                        disabled={busy}
                        onClick={(e) => {
                            e.preventDefault()
                            onConfirm()
                        }}
                        className={destructive ? 'bg-destructive text-destructive-foreground hover:bg-destructive/90' : undefined}
                    >
                        {confirm}
                    </AlertDialogAction>
                    <AlertDialogCancel disabled={busy} className="mt-0">
                        انصراف
                    </AlertDialogCancel>
                </AlertDialogFooter>
            </AlertDialogContent>
        </AlertDialog>
    )
}

/** Whether <html> carries `dark` right now, following the theme toggle. */
export function useIsDark(): boolean {
    const read = () => document.documentElement.classList.contains('dark')
    const [dark, setDark] = useState(read)
    useEffect(() => {
        const observer = new MutationObserver(() => setDark(read()))
        observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
        return () => observer.disconnect()
    }, [])
    return dark
}

/** A label and a value with a copy button, for what the reseller must hand on once. */
export function CopyRow({ label, value }: { label: string; value: string }) {
    return (
        <div className="space-y-1">
            <div className="pf-caption text-muted-foreground">{label}</div>
            <div className="flex items-center gap-2">
                <code
                    dir="ltr"
                    className="min-w-0 flex-1 select-all break-all rounded-lg border border-input bg-muted/40 px-3 py-2 text-start font-mono text-sm"
                >
                    {value}
                </code>
                <CopyButton value={value} label={`کپی ${label}`} />
            </div>
        </div>
    )
}
