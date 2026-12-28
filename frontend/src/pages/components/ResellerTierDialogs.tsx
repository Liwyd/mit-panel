import { useEffect, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { panelAPI, superadminResellerAPI } from '@/lib/api'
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
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import type { AdminOutput, ResellerAttachPreview, ResellerSummary } from '@/types'
import { fa } from '../profit/format'
import { PanelChoice } from '../reseller/parts'

/** Where an admin stands in the reseller («نماینده») tier. */
export type AdminTier =
    | { kind: 'reseller'; reseller: ResellerSummary; parent: ResellerSummary | null }
    | { kind: 'member'; reseller: ResellerSummary }
    | { kind: 'plain' }

/** The same label the reseller's own bot shows: their brand, else their username. */
export function resellerLabel(reseller: ResellerSummary): string {
    return reseller.brand_name || reseller.username
}

/** «نماینده», and for a nested one its level and the reseller above it. */
function resellerTierText({ reseller, parent }: { reseller: ResellerSummary; parent: ResellerSummary | null }): string {
    const above = parent ? resellerLabel(parent) : reseller.parent_username
    if (!above) return 'نماینده'
    return `نماینده${reseller.level ? ` · سطح ${fa(reseller.level)}` : ''} · زیرمجموعه‌ی ${above}`
}

/** Small pills next to an admin's name; nothing for an admin outside the tier. */
export function TierBadge({ tier, className }: { tier: AdminTier; className?: string }) {
    if (tier.kind === 'plain') return null
    return (
        <span
            dir="rtl"
            className={`inline-flex items-center rounded-full border border-transparent bg-primary/10 px-2 py-0.5 text-xs font-bold text-primary ${className ?? ''}`}
        >
            {tier.kind === 'member' ? `زیرمجموعه‌ی ${resellerLabel(tier.reseller)}` : resellerTierText(tier)}
            {tier.kind === 'reseller' && typeof tier.reseller.subtree_admins === 'number' && (
                <span className="ms-2 font-normal text-muted-foreground">
                    {fa(tier.reseller.subtree_admins)} ادمین · {fa(Number((tier.reseller.subtree_granted_gb ?? 0).toFixed(2)))} GB اعطاشده از این نماینده
                </span>
            )}
        </span>
    )
}

export function AttachDialog({
    admin,
    resellers,
    onClose,
    onDone,
}: {
    admin: AdminOutput | null
    resellers: ResellerSummary[]
    onClose: () => void
    onDone: () => void
}) {
    return (
        <Dialog open={admin !== null} onOpenChange={(open) => !open && onClose()}>
            <DialogContent dir="rtl" lang="fa" className="max-h-[90dvh] max-w-sm overflow-y-auto">
                {admin && <AttachForm key={admin.id} admin={admin} resellers={resellers} onClose={onClose} onDone={onDone} />}
            </DialogContent>
        </Dialog>
    )
}

function AttachForm({
    admin,
    resellers,
    onClose,
    onDone,
}: {
    admin: AdminOutput
    resellers: ResellerSummary[]
    onClose: () => void
    onDone: () => void
}) {
    const [target, setTarget] = useState('')
    const [saving, setSaving] = useState(false)
    const [preview, setPreview] = useState<ResellerAttachPreview | null>(null)
    const [previewError, setPreviewError] = useState<string | null>(null)
    const [loadingPreview, setLoadingPreview] = useState(false)

    useEffect(() => {
        if (!target) {
            setPreview(null)
            setPreviewError(null)
            return
        }
        let live = true
        setLoadingPreview(true)
        setPreview(null)
        setPreviewError(null)
        superadminResellerAPI.attachPreview(Number(target), admin.id)
            .then((result) => live && setPreview(result))
            .catch((err) => live && setPreviewError(err instanceof Error ? err.message : 'پیش‌نمایش انتقال بارگذاری نشد'))
            .finally(() => live && setLoadingPreview(false))
        return () => { live = false }
    }, [target, admin.id])

    const submit = async () => {
        if (!target || !preview?.can_attach || loadingPreview) return
        try {
            setSaving(true)
            await superadminResellerAPI.attach(Number(target), admin.id, Boolean(preview?.weekly_mode))
            toast.success(`${admin.username} به نماینده افزوده شد`)
            onDone()
            onClose()
        } catch (err) {
            toast.error(err instanceof Error && err.message ? err.message : 'افزودن به نماینده انجام نشد')
        } finally {
            setSaving(false)
        }
    }

    return (
        <>
            <DialogHeader className="pe-8 text-start sm:text-start">
                <DialogTitle>افزودن به نماینده</DialogTitle>
                <DialogDescription>
                    <bdi dir="ltr" className="font-mono">{admin.username}</bdi> با حفظ حجم و کاربرانش به نماینده منتقل می‌شود. پس از انتقال، شارژ جدید فقط از مسیر نماینده انجام می‌شود.
                </DialogDescription>
            </DialogHeader>
            <Select value={target} disabled={saving} onValueChange={setTarget} dir="rtl">
                <SelectTrigger aria-label="نماینده">
                    <SelectValue placeholder="انتخاب نماینده…" />
                </SelectTrigger>
                <SelectContent dir="rtl">
                    {resellers.map((r) => (
                        <SelectItem key={r.admin_id} value={String(r.admin_id)}>
                            {resellerLabel(r)}
                            {r.brand_name && r.brand_name !== r.username ? ` (${r.username})` : ''}
                        </SelectItem>
                    ))}
                </SelectContent>
            </Select>
            {target && (
                <div className="space-y-2 rounded-xl border bg-muted/30 p-3 text-sm" aria-live="polite">
                    {loadingPreview && <p className="text-muted-foreground">در حال بررسی انتقال…</p>}
                    {previewError && <p className="text-destructive">{previewError}</p>}
                    {preview && (
                        <>
                            <p>حجم اولیه: <bdi dir="ltr">{fa(Number((preview.initial_bytes / 2 ** 30).toFixed(2)))} GB</bdi></p>
                            <p>حجم ماندهٔ قابل استفاده: <bdi dir="ltr">{fa(Number((preview.traffic_bytes / 2 ** 30).toFixed(2)))} GB</bdi></p>
                            <p>{preview.billing === 'metered' ? 'مصرف واقعی این پنل در فاکتور هفتگی نماینده محاسبه می‌شود.' : 'شارژهای بعدی از ماندهٔ نماینده کم می‌شود.'}</p>
                            {preview.weekly_mode && <p>با تأیید انتقال، خرید اعتباری مستقیم این پنل متوقف می‌شود.</p>}
                            {(preview.debt_toman > 0 || preview.pending_invoices_toman > 0) && (
                                <p>بدهی و فاکتورهای قبلی (مجموع {fa(preview.debt_toman + preview.pending_invoices_toman)} تومان) نزد MIT می‌مانند و به نماینده منتقل نمی‌شوند.</p>
                            )}
                            {preview.shared_telegram && <p>این ادمین و نماینده از یک حساب تلگرام استفاده می‌کنند؛ این مورد مجاز است.</p>}
                            {preview.blockers.length > 0 && <ul className="list-inside list-disc text-destructive">{preview.blockers.map((reason) => <li key={reason}>{reason}</li>)}</ul>}
                            {!preview.can_attach && <p className="font-bold text-destructive">تا رفع موارد بالا انتقال ممکن نیست.</p>}
                        </>
                    )}
                </div>
            )}
            <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-start">
                <Button onClick={submit} disabled={!target || saving || loadingPreview || !preview?.can_attach}>
                    {saving && <Loader2 className="me-2 h-4 w-4 animate-spin" />}
                    افزودن
                </Button>
                <Button variant="outline" onClick={onClose} disabled={saving}>
                    انصراف
                </Button>
            </div>
        </>
    )
}

export function DetachDialog({
    target,
    onClose,
    onDone,
}: {
    target: { admin: AdminOutput; reseller: ResellerSummary } | null
    onClose: () => void
    onDone: () => void
}) {
    const [saving, setSaving] = useState(false)

    const submit = async () => {
        if (!target) return
        try {
            setSaving(true)
            await superadminResellerAPI.detach(target.reseller.admin_id, target.admin.id)
            toast.success(`${target.admin.username} از نماینده جدا شد`)
            onDone()
            onClose()
        } catch (err) {
            toast.error(err instanceof Error && err.message ? err.message : 'جداکردن از نماینده انجام نشد')
        } finally {
            setSaving(false)
        }
    }

    return (
        <AlertDialog open={target !== null} onOpenChange={(open) => !open && !saving && onClose()}>
            <AlertDialogContent dir="rtl" lang="fa">
                <AlertDialogHeader className="text-start sm:text-start">
                    <AlertDialogTitle>جداکردن از نماینده</AlertDialogTitle>
                    <AlertDialogDescription>
                        {target && (
                            <>
                                <bdi dir="ltr" className="font-mono">{target.admin.username}</bdi> از «{resellerLabel(target.reseller)}» جدا می‌شود و دوباره مستقیم زیر نظر خودتان قرار می‌گیرد.
                            </>
                        )}
                    </AlertDialogDescription>
                </AlertDialogHeader>
                <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-start">
                    <AlertDialogAction
                        disabled={saving}
                        onClick={(e) => {
                            e.preventDefault()
                            submit()
                        }}
                    >
                        جدا کن
                    </AlertDialogAction>
                    <AlertDialogCancel disabled={saving} className="mt-0">
                        انصراف
                    </AlertDialogCancel>
                </div>
            </AlertDialogContent>
        </AlertDialog>
    )
}

/**
 * Appoint an admin as a reseller, or change which panels a reseller has. Under
 * another reseller the choice is limited to that reseller's own panels.
 */
export interface PanelsTarget {
    adminId: number
    username: string
    /** The reseller above, if any. */
    parent: ResellerSummary | null
    /** Set when editing an existing reseller's panels, unset when appointing. */
    reseller?: ResellerSummary
    ownPanel: string
}

export function ResellerPanelsDialog({
    target,
    onClose,
    onDone,
}: {
    target: PanelsTarget | null
    onClose: () => void
    onDone: () => void
}) {
    return (
        <Dialog open={target !== null} onOpenChange={(open) => !open && onClose()}>
            <DialogContent dir="rtl" lang="fa" className="max-h-[90vh] max-w-sm overflow-y-auto">
                {target && <PanelsForm key={target.adminId} target={target} onClose={onClose} onDone={onDone} />}
            </DialogContent>
        </Dialog>
    )
}

function PanelsForm({ target, onClose, onDone }: { target: PanelsTarget; onClose: () => void; onDone: () => void }) {
    const editing = target.reseller !== undefined
    const [panels, setPanels] = useState<string[] | null>(null)
    const [failed, setFailed] = useState(false)
    const [chosen, setChosen] = useState<string[]>([])
    const [saving, setSaving] = useState(false)

    useEffect(() => {
        let live = true
        panelAPI
            .getPanels()
            .then((list) => {
                if (!live) return
                const allowed = target.parent?.panels
                const names = list
                    .filter((p) => p.is_active && p.panel_type === 'marzban' && (!allowed || allowed.includes(p.name)))
                    .map((p) => p.name)
                setPanels(names)
                const current = target.reseller ? target.reseller.panels : [target.ownPanel]
                setChosen(current.filter((name) => names.includes(name)))
            })
            .catch(() => live && setFailed(true))
        return () => {
            live = false
        }
    }, [target])

    const submit = async () => {
        if (!chosen.length) return
        try {
            setSaving(true)
            if (editing) await superadminResellerAPI.setPanels(target.adminId, chosen)
            else await superadminResellerAPI.promote(target.adminId, chosen)
            toast.success(editing ? 'پنل‌های نماینده ذخیره شد' : `${target.username} نماینده شد`)
            onDone()
            onClose()
        } catch (err) {
            toast.error(err instanceof Error && err.message ? err.message : 'انجام نشد')
        } finally {
            setSaving(false)
        }
    }

    return (
        <>
            <DialogHeader className="pe-8 text-start sm:text-start">
                <DialogTitle>{editing ? 'پنل‌های نماینده' : 'تبدیل به نماینده'}</DialogTitle>
                <DialogDescription>
                    <bdi dir="ltr" className="font-mono">{target.username}</bdi>
                    {editing
                        ? ' فقط روی پنل‌های انتخاب‌شده می‌تواند ادمین بسازد.'
                        : ' نماینده می‌شود: ادمین می‌سازد و حجم می‌دهد و برند و لینک ورود خودش را دارد. حجم و کاربرانش تغییری نمی‌کنند.'}
                    {!editing && target.parent && ` همچنان زیرمجموعه‌ی «${resellerLabel(target.parent)}» می‌ماند.`}
                </DialogDescription>
            </DialogHeader>
            {failed ? (
                <p className="text-sm text-destructive">دریافت فهرست پنل‌ها انجام نشد؛ پنجره را ببندید و دوباره تلاش کنید.</p>
            ) : panels === null ? (
                <div className="flex justify-center py-6">
                    <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
                </div>
            ) : (
                <PanelChoice panels={panels} value={chosen} onChange={setChosen} />
            )}
            <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-start">
                <Button onClick={submit} disabled={!chosen.length || saving}>
                    {saving && <Loader2 className="me-2 h-4 w-4 animate-spin" />}
                    {editing ? 'ذخیره' : 'تبدیل به نماینده'}
                </Button>
                <Button variant="outline" onClick={onClose} disabled={saving}>
                    انصراف
                </Button>
            </div>
        </>
    )
}

export function RevokeDialog({
    target,
    onClose,
    onDone,
}: {
    target: { reseller: ResellerSummary; parent: ResellerSummary | null } | null
    onClose: () => void
    onDone: () => void
}) {
    const [saving, setSaving] = useState(false)

    const submit = async () => {
        if (!target) return
        try {
            setSaving(true)
            await superadminResellerAPI.revoke(target.reseller.admin_id)
            toast.success(`نمایندگی ${target.reseller.username} لغو شد`)
            onDone()
            onClose()
        } catch (err) {
            toast.error(err instanceof Error && err.message ? err.message : 'لغو نمایندگی انجام نشد')
        } finally {
            setSaving(false)
        }
    }

    return (
        <AlertDialog open={target !== null} onOpenChange={(open) => !open && !saving && onClose()}>
            <AlertDialogContent dir="rtl" lang="fa">
                <AlertDialogHeader className="text-start sm:text-start">
                    <AlertDialogTitle>لغو نمایندگی</AlertDialogTitle>
                    <AlertDialogDescription>
                        {target && (
                            <>
                                نمایندگی <bdi dir="ltr" className="font-mono">{target.reseller.username}</bdi> لغو می‌شود.{' '}
                                {target.parent
                                    ? `ادمین‌هایش به «${resellerLabel(target.parent)}» منتقل می‌شوند و خودش زیرمجموعه‌ی همان نماینده می‌ماند.`
                                    : 'ادمین‌های مستقیمش دوباره زیر نظر خودتان قرار می‌گیرند، نماینده‌های زیرمجموعه‌اش با ادمین‌هایشان مستقل می‌شوند و ربات اختصاصی‌اش متوقف می‌شود.'}
                            </>
                        )}
                    </AlertDialogDescription>
                </AlertDialogHeader>
                <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-start">
                    <AlertDialogAction
                        disabled={saving}
                        className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
                        onClick={(e) => {
                            e.preventDefault()
                            submit()
                        }}
                    >
                        لغو نمایندگی
                    </AlertDialogAction>
                    <AlertDialogCancel disabled={saving} className="mt-0">
                        انصراف
                    </AlertDialogCancel>
                </div>
            </AlertDialogContent>
        </AlertDialog>
    )
}
