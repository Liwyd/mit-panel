import { useEffect, useState } from 'react'
import { History, Loader2, Plus, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { profitAPI, type CostHistoryEntry } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from '@/components/ui/dialog'
import { parseNumber } from './format'

type Draft = { start_date: string; cost_per_gb: string }

function today() {
    const parts = new Intl.DateTimeFormat('en', {
        timeZone: 'Asia/Tehran', year: 'numeric', month: '2-digit', day: '2-digit',
    }).formatToParts(new Date())
    return ['year', 'month', 'day'].map((type) => parts.find((p) => p.type === type)?.value).join('-')
}

export function CostHistoryDialog({ onSaved }: { onSaved: () => void }) {
    const [open, setOpen] = useState(false)
    return (
        <Dialog open={open} onOpenChange={setOpen}>
            <DialogTrigger asChild>
                <Button variant="outline" className="gap-2">
                    <History className="h-4 w-4" /> تاریخچه هزینه هر گیگ
                </Button>
            </DialogTrigger>
            <DialogContent dir="rtl" lang="fa" className="max-h-[90vh] overflow-y-auto sm:max-w-xl">
                {open && <HistoryForm onClose={() => setOpen(false)} onSaved={onSaved} />}
            </DialogContent>
        </Dialog>
    )
}

function HistoryForm({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
    const [rows, setRows] = useState<Draft[] | null>(null)
    const [baseline, setBaseline] = useState<number | null>(null)
    const [failed, setFailed] = useState(false)
    const [saving, setSaving] = useState(false)
    const [attempt, setAttempt] = useState(0)
    useEffect(() => {
        let cancelled = false
        setFailed(false)
        setRows(null)
        profitAPI.costHistory().then((history) => {
            if (!cancelled) {
                setBaseline(history.baseline_cost_per_gb)
                setRows(history.history.map((h: CostHistoryEntry) => ({ start_date: h.start_date, cost_per_gb: String(h.cost_per_gb) })))
            }
        }).catch(() => { if (!cancelled) setFailed(true) })
        return () => { cancelled = true }
    }, [attempt])

    const change = (index: number, patch: Partial<Draft>) => {
        setRows((current) => current?.map((row, i) => i === index ? { ...row, ...patch } : row) ?? null)
    }
    const save = async () => {
        if (!rows) return
        const history = rows.map((row) => ({ start_date: row.start_date, cost_per_gb: parseNumber(row.cost_per_gb) }))
        if (history.some((h) => !/^\d{4}-\d{2}-\d{2}$/.test(h.start_date) || !Number.isFinite(h.cost_per_gb) || h.cost_per_gb < 0 || h.cost_per_gb > 1_000_000)) {
            toast.error('تاریخ و هزینه هر گیگ را درست وارد کنید')
            return
        }
        if (new Set(history.map((h) => h.start_date)).size !== history.length) {
            toast.error('تاریخ شروع تکراری است')
            return
        }
        try {
            setSaving(true)
            await profitAPI.updateCostHistory(history.sort((a, b) => a.start_date.localeCompare(b.start_date)))
            toast.success('تاریخچه هزینه ذخیره شد')
            onSaved()
            onClose()
        } catch (err) {
            toast.error(err instanceof Error ? err.message : 'ذخیره تاریخچه انجام نشد')
        } finally {
            setSaving(false)
        }
    }

    return (
        <>
            <DialogHeader className="text-start">
                <DialogTitle>تاریخچه هزینه هر گیگ</DialogTitle>
                <DialogDescription>هر هزینه از تاریخ شروع تا تاریخ تغییر بعدی در محاسبه سود و نمودارها اعمال می‌شود. تاریخ‌ها میلادی هستند.</DialogDescription>
            </DialogHeader>
            {failed ? (
                <div className="space-y-2"><p>دریافت تاریخچه انجام نشد.</p><Button variant="outline" onClick={() => setAttempt((n) => n + 1)}>تلاش دوباره</Button></div>
            ) : rows === null ? (
                <p className="text-sm text-muted-foreground">در حال بارگذاری…</p>
            ) : (
                <div className="space-y-4">
                    <p className="rounded-md border p-3 text-sm text-muted-foreground">
                        هزینه پایه پیش از نخستین تغییر {baseline === null ? '—' : new Intl.NumberFormat('fa-IR').format(baseline)} تومان است.
                    </p>
                    {rows.map((row, index) => (
                        <div key={index} className="space-y-2 rounded-md border p-3">
                            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                                <div className="space-y-1">
                                    <Label htmlFor={`history-date-${index}`}>تاریخ شروع</Label>
                                    <Input id={`history-date-${index}`} type="date" dir="ltr" value={row.start_date} onChange={(e) => change(index, { start_date: e.target.value })} />
                                </div>
                                <div className="space-y-1">
                                    <Label htmlFor={`history-cost-${index}`}>هزینه هر گیگ (تومان)</Label>
                                    <Input id={`history-cost-${index}`} inputMode="decimal" value={row.cost_per_gb} onChange={(e) => change(index, { cost_per_gb: e.target.value })} />
                                </div>
                            </div>
                            <Button size="sm" variant="ghost" className="gap-1 text-destructive" onClick={() => setRows(rows.filter((_, i) => i !== index))}>
                                <Trash2 className="h-4 w-4" /> حذف
                            </Button>
                        </div>
                    ))}
                    <Button variant="outline" className="gap-2" onClick={() => setRows([...rows, { start_date: today(), cost_per_gb: '' }])}>
                        <Plus className="h-4 w-4" /> افزودن تغییر
                    </Button>
                    <div className="flex gap-2">
                        <Button disabled={saving} onClick={save}>{saving && <Loader2 className="me-2 h-4 w-4 animate-spin" />}ذخیره</Button>
                        <Button variant="outline" onClick={onClose}>انصراف</Button>
                    </div>
                </div>
            )}
        </>
    )
}
