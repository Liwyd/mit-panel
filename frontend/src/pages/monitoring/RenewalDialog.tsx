import { useEffect, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { serverAPI, type BillingCurrency, type ServerRenewal } from '@/lib/api'
import { quoteTime, renewalStatusLabel } from '@/lib/renewal-format'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { faFactor, parseNumber } from '../profit/format'

export function RenewalDialog({ server, onClose, onSaved }: {
    server: { id: number; name: string } | null
    onClose: () => void
    onSaved: () => void
}) {
    return (
        <Dialog open={server !== null} onOpenChange={(open) => { if (!open) onClose() }}>
            <DialogContent dir="rtl" lang="fa" className="max-h-[90vh] overflow-y-auto sm:max-w-md">
                {server && <RenewalForm key={server.id} server={server} onClose={onClose} onSaved={onSaved} />}
            </DialogContent>
        </Dialog>
    )
}

function RenewalForm({ server, onClose, onSaved }: {
    server: { id: number; name: string }
    onClose: () => void
    onSaved: () => void
}) {
    const [data, setData] = useState<ServerRenewal | null>(null)
    const [amount, setAmount] = useState('')
    const [day, setDay] = useState('')
    const [currency, setCurrency] = useState<BillingCurrency>('TOMAN')
    const [failed, setFailed] = useState(false)
    const [attempt, setAttempt] = useState(0)
    const [saving, setSaving] = useState(false)

    useEffect(() => {
        let cancelled = false
        setFailed(false)
        serverAPI.renewal(server.id).then((value) => {
            if (cancelled) return
            setData(value)
            setAmount(value.amount === null ? '' : String(value.amount))
            setDay(value.day === null ? '' : String(value.day))
            setCurrency(value.currency)
        }).catch(() => { if (!cancelled) setFailed(true) })
        return () => { cancelled = true }
    }, [server.id, attempt])

    const save = async () => {
        const disabled = amount.trim() === '' && day.trim() === ''
        const parsedAmount = parseNumber(amount)
        const parsedDay = parseNumber(day)
        if (!disabled && (!Number.isFinite(parsedAmount) || parsedAmount <= 0 ||
            parsedAmount > (currency === 'TOMAN' ? 1e12 : 1e6) ||
            !Number.isInteger(parsedDay) || parsedDay < 1 || parsedDay > 31)) {
            toast.error('مبلغ مثبت و روز میلادی بین ۱ تا ۳۱ وارد کنید')
            return
        }
        try {
            setSaving(true)
            await serverAPI.updateRenewal(server.id, {
                amount: disabled ? null : parsedAmount,
                currency,
                day: disabled ? null : parsedDay,
            })
            toast.success('تنظیمات تمدید ذخیره شد')
            onSaved()
            onClose()
        } catch (err) {
            toast.error(err instanceof Error ? err.message : 'ذخیره تمدید انجام نشد')
        } finally {
            setSaving(false)
        }
    }

    return (
        <>
            <DialogHeader className="text-start">
                <DialogTitle>تمدید ماهانه {server.name}</DialogTitle>
                <DialogDescription>روز تمدید بر اساس تقویم میلادی و ساعت تهران است. برای ماه‌های کوتاه‌تر، آخرین روز ماه استفاده می‌شود.</DialogDescription>
            </DialogHeader>
            {failed ? (
                <div><p>دریافت تنظیمات انجام نشد.</p><Button variant="outline" onClick={() => setAttempt((n) => n + 1)}>تلاش دوباره</Button></div>
            ) : !data ? <p className="text-sm text-muted-foreground">در حال بارگذاری…</p> : (
                <div className="space-y-4">
                    <div className="rounded-md border p-3 text-sm">
                        <p>{renewalStatusLabel[data.status]} {data.next_renewal_date && <>· <bdi>{data.next_renewal_date}</bdi></>}</p>
                        {data.rate_toman != null && <p>نرخ ثبت‌شده: {faFactor(data.rate_toman)} تومان</p>}
                        {data.cost_toman != null && <p>هزینه ثبت‌شده: {faFactor(data.cost_toman)} تومان</p>}
                        {data.quote_at && <p className="text-muted-foreground">زمان نرخ: {quoteTime(data.quote_at)}</p>}
                        {data.quote_fetched_at && <p className="text-muted-foreground">زمان دریافت: {quoteTime(data.quote_fetched_at)}</p>}
                    </div>
                    <div className="space-y-1">
                        <Label htmlFor="renewal-amount">مبلغ ماهانه</Label>
                        <Input id="renewal-amount" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} />
                    </div>
                    <div className="space-y-1">
                        <Label>ارز</Label>
                        <Select value={currency} onValueChange={(v) => setCurrency(v as BillingCurrency)}>
                            <SelectTrigger aria-label="ارز"><SelectValue /></SelectTrigger>
                            <SelectContent>
                                <SelectItem value="TOMAN">تومان</SelectItem>
                                <SelectItem value="USD">دلار آمریکا</SelectItem>
                                <SelectItem value="EUR">یورو</SelectItem>
                            </SelectContent>
                        </Select>
                    </div>
                    <div className="space-y-1">
                        <Label htmlFor="renewal-day">روز تمدید میلادی</Label>
                        <Input id="renewal-day" inputMode="numeric" value={day} onChange={(e) => setDay(e.target.value)} />
                    </div>
                    <div className="flex flex-wrap gap-2">
                        <Button onClick={save} disabled={saving}>{saving && <Loader2 className="me-2 h-4 w-4 animate-spin" />}ذخیره</Button>
                        <Button variant="outline" onClick={() => { setAmount(''); setDay('') }}>پاک کردن تنظیم تمدید</Button>
                        <Button variant="ghost" onClick={onClose}>انصراف</Button>
                    </div>
                </div>
            )}
        </>
    )
}
