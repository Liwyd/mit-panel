import { useCallback, useEffect, useState } from 'react'
import { Loader2, Pencil, Plus, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { resellerAPI } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { cn } from '@/lib/utils'
import type { ResellerCode } from '@/types'
import { fa, parseNumber } from '../profit/format'
import { Num, Quiet, SectionCard, SkeletonCard } from '../profit/parts'
import { Chip, ConfirmDialog, failure } from './parts'

const CODE_RE = /^[A-Z0-9_-]{3,24}$/

function validPercent(value: number): boolean {
    return Number.isInteger(value) && value >= 1 && value <= 90
}

export function CodesSection() {
    const [codes, setCodes] = useState<ResellerCode[] | null>(null)
    const [failed, setFailed] = useState<string | null>(null)
    const [code, setCode] = useState('')
    const [percent, setPercent] = useState('')
    const [adding, setAdding] = useState(false)
    const [editing, setEditing] = useState<ResellerCode | null>(null)
    const [removing, setRemoving] = useState<ResellerCode | null>(null)
    const [busy, setBusy] = useState<string | null>(null)

    const load = useCallback(async () => {
        try {
            setCodes(await resellerAPI.codes())
            setFailed(null)
        } catch (err) {
            setFailed(failure(err, 'دریافت کدهای تخفیف انجام نشد'))
        }
    }, [])

    useEffect(() => {
        load()
    }, [load])

    const add = async () => {
        const value = code.trim().toUpperCase()
        const pct = parseNumber(percent)
        if (!CODE_RE.test(value)) {
            toast.error('کد باید ۳ تا ۲۴ نویسه از حروف انگلیسی، عدد، _ و - باشد')
            return
        }
        if (!validPercent(pct)) {
            toast.error('درصد تخفیف باید عددی صحیح از ۱ تا ۹۰ باشد')
            return
        }
        try {
            setAdding(true)
            const created = await resellerAPI.createCode(value, pct)
            setCodes((list) => [...(list ?? []), created].sort((a, b) => a.code.localeCompare(b.code)))
            setCode('')
            setPercent('')
            toast.success('کد تخفیف ساخته شد')
        } catch (err) {
            toast.error(failure(err, 'ساخت کد انجام نشد'))
        } finally {
            setAdding(false)
        }
    }

    const patch = async (target: ResellerCode, change: { percent?: number; enabled?: boolean }, done?: string) => {
        try {
            setBusy(target.code)
            const updated = await resellerAPI.updateCode(target.code, change)
            setCodes((list) => (list ?? []).map((c) => (c.code === updated.code ? updated : c)))
            if (done) toast.success(done)
            return true
        } catch (err) {
            toast.error(failure(err, 'تغییر کد انجام نشد'))
            return false
        } finally {
            setBusy(null)
        }
    }

    const remove = async () => {
        if (!removing) return
        try {
            setBusy(removing.code)
            await resellerAPI.deleteCode(removing.code)
            setCodes((list) => (list ?? []).filter((c) => c.code !== removing.code))
            toast.success('کد حذف شد')
            setRemoving(null)
        } catch (err) {
            toast.error(failure(err, 'حذف کد انجام نشد'))
        } finally {
            setBusy(null)
        }
    }

    return (
        <SectionCard title="کدهای تخفیف" subtitle="ادمین‌ها هنگام خرید حجم در ربات شما از این کدها استفاده می‌کنند">
            <div className="space-y-4">
                <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
                    <div className="min-w-0 flex-1 space-y-1.5">
                        <Label htmlFor="rs-code" className="pf-body font-bold">
                            کد
                        </Label>
                        <Input
                            id="rs-code"
                            dir="ltr"
                            autoCapitalize="characters"
                            autoComplete="off"
                            spellCheck={false}
                            maxLength={24}
                            className="font-mono uppercase"
                            placeholder="NEWYEAR"
                            value={code}
                            onChange={(e) => setCode(e.target.value.replace(/\s/g, ''))}
                            onKeyDown={(e) => e.key === 'Enter' && add()}
                        />
                    </div>
                    <div className="w-full space-y-1.5 sm:w-36">
                        <Label htmlFor="rs-code-pct" className="pf-body font-bold">
                            درصد تخفیف
                        </Label>
                        <Input
                            id="rs-code-pct"
                            dir="ltr"
                            inputMode="numeric"
                            autoComplete="off"
                            placeholder="10"
                            value={percent}
                            onChange={(e) => setPercent(e.target.value)}
                            onKeyDown={(e) => e.key === 'Enter' && add()}
                        />
                    </div>
                    <Button onClick={add} disabled={adding} className="gap-1.5">
                        {adding ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plus className="h-4 w-4" />}
                        افزودن
                    </Button>
                </div>

                {codes === null && !failed && <SkeletonCard height="8rem" />}
                {failed && codes === null && (
                    <>
                        <Quiet>{failed}</Quiet>
                        <div className="flex justify-center">
                            <Button variant="outline" onClick={load}>
                                تلاش دوباره
                            </Button>
                        </div>
                    </>
                )}
                {codes !== null && codes.length === 0 && <Quiet>هنوز کد تخفیفی نساخته‌اید.</Quiet>}
                {codes !== null && codes.length > 0 && (
                    <ul className="divide-y rounded-xl border">
                        {codes.map((c) => (
                            <li key={c.code} className={cn('flex flex-wrap items-center gap-x-4 gap-y-2 px-3 py-3 sm:px-4', !c.enabled && 'opacity-70')}>
                                <span dir="ltr" className="min-w-0 truncate font-mono text-sm font-bold">
                                    {c.code}
                                </span>
                                <Chip tone="info">
                                    <Num>{fa(c.percent)}</Num>٪ تخفیف
                                </Chip>
                                <span className="pf-caption text-muted-foreground">
                                    <Num>{fa(c.uses)}</Num> بار استفاده
                                </span>
                                <span className="ms-auto flex items-center gap-1">
                                    <Button
                                        variant="outline"
                                        size="sm"
                                        disabled={busy === c.code}
                                        onClick={() => patch(c, { enabled: !c.enabled }, c.enabled ? 'کد غیرفعال شد' : 'کد فعال شد')}
                                    >
                                        {c.enabled ? 'غیرفعال کردن' : 'فعال کردن'}
                                    </Button>
                                    <Button variant="ghost" size="icon" className="h-9 w-9" aria-label={`ویرایش ${c.code}`} title="ویرایش درصد" onClick={() => setEditing(c)}>
                                        <Pencil className="h-4 w-4" />
                                    </Button>
                                    <Button
                                        variant="ghost"
                                        size="icon"
                                        className="h-9 w-9 text-destructive hover:text-destructive"
                                        aria-label={`حذف ${c.code}`}
                                        title="حذف"
                                        onClick={() => setRemoving(c)}
                                    >
                                        <Trash2 className="h-4 w-4" />
                                    </Button>
                                </span>
                            </li>
                        ))}
                    </ul>
                )}
            </div>

            <EditPercent
                code={editing}
                onClose={() => setEditing(null)}
                onSave={async (pct) => {
                    if (!editing) return
                    if (await patch(editing, { percent: pct }, 'درصد تخفیف تغییر کرد')) setEditing(null)
                }}
            />
            <ConfirmDialog
                open={removing !== null}
                destructive
                busy={busy !== null && busy === removing?.code}
                title="حذف کد تخفیف"
                description={
                    <>
                        کد <bdi dir="ltr" className="font-mono font-bold">{removing?.code}</bdi> برای همیشه حذف می‌شود.
                    </>
                }
                confirm="حذف کن"
                onCancel={() => setRemoving(null)}
                onConfirm={remove}
            />
        </SectionCard>
    )
}

function EditPercent({ code, onClose, onSave }: { code: ResellerCode | null; onClose: () => void; onSave: (percent: number) => Promise<void> }) {
    return (
        <Dialog open={code !== null} onOpenChange={(open) => !open && onClose()}>
            <DialogContent dir="rtl" lang="fa" className="profit-page max-w-sm">
                {code && <EditForm key={code.code} code={code} onClose={onClose} onSave={onSave} />}
            </DialogContent>
        </Dialog>
    )
}

function EditForm({ code, onClose, onSave }: { code: ResellerCode; onClose: () => void; onSave: (percent: number) => Promise<void> }) {
    const [value, setValue] = useState(String(code.percent))
    const [saving, setSaving] = useState(false)
    const submit = async () => {
        const pct = parseNumber(value)
        if (!validPercent(pct)) {
            toast.error('درصد تخفیف باید عددی صحیح از ۱ تا ۹۰ باشد')
            return
        }
        setSaving(true)
        try {
            await onSave(pct)
        } finally {
            setSaving(false)
        }
    }
    return (
        <>
            <DialogHeader className="pe-8 text-start sm:text-start">
                <DialogTitle className="tracking-normal">ویرایش کد</DialogTitle>
                <DialogDescription className="pf-body">
                    درصد تخفیف <bdi dir="ltr" className="font-mono font-bold">{code.code}</bdi> را تغییر دهید.
                </DialogDescription>
            </DialogHeader>
            <div className="space-y-1.5">
                <Label htmlFor="rs-code-edit" className="pf-body font-bold">
                    درصد تخفیف
                </Label>
                <Input
                    id="rs-code-edit"
                    dir="ltr"
                    inputMode="numeric"
                    autoFocus
                    value={value}
                    onChange={(e) => setValue(e.target.value)}
                    onKeyDown={(e) => e.key === 'Enter' && submit()}
                />
            </div>
            <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-start">
                <Button onClick={submit} disabled={saving}>
                    {saving && <Loader2 className="me-2 h-4 w-4 animate-spin" />}
                    ذخیره
                </Button>
                <Button variant="outline" onClick={onClose} disabled={saving}>
                    انصراف
                </Button>
            </div>
        </>
    )
}
