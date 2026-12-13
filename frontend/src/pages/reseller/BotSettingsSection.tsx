import { useState } from 'react'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { resellerAPI } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import type { ResellerMe, ResellerSettings } from '@/types'
import { fa, parseNumber } from '../profit/format'
import { SectionCard } from '../profit/parts'
import { Chip, failure } from './parts'

const text = (value: string | number | null | undefined) => (value === null || value === undefined ? '' : String(value))

/** Card number as typed: Persian digits, spaces and dashes are fine; the server wants 12-19 digits. */
function cardDigits(value: string): string {
    return value.replace(/[۰-۹]/g, (d) => String(d.charCodeAt(0) - 0x06f0)).replace(/[\s-]/g, '')
}

function Field({ id, label, hint, children }: { id: string; label: string; hint?: string; children: React.ReactNode }) {
    return (
        <div className="space-y-1.5">
            <Label htmlFor={id} className="pf-body font-bold">
                {label}
            </Label>
            {children}
            {hint && <p className="pf-caption text-muted-foreground">{hint}</p>}
        </div>
    )
}

export function BotSettingsSection({
    settings,
    bot,
    onSaved,
}: {
    settings: ResellerSettings
    bot: ResellerMe['bot']
    onSaved: (settings: ResellerSettings) => void
}) {
    const [card, setCard] = useState(text(settings.card_number))
    const [holder, setHolder] = useState(text(settings.card_holder))
    const [minGb, setMinGb] = useState(text(settings.min_gb))
    const [maxGb, setMaxGb] = useState(text(settings.max_gb))
    const [price, setPrice] = useState(text(settings.price_per_gb))
    const [saving, setSaving] = useState(false)

    const save = async () => {
        const digits = cardDigits(card)
        if (digits && (!/^\d{12,19}$/.test(digits))) {
            toast.error('شماره کارت باید ۱۲ تا ۱۹ رقم باشد')
            return
        }
        const holderText = holder.trim()
        if (holderText && (holderText.length < 2 || holderText.length > 60 || /[<>]/.test(holderText))) {
            toast.error('نام صاحب کارت باید ۲ تا ۶۰ نویسه باشد و < یا > نداشته باشد')
            return
        }
        const num = (raw: string): number | null => (raw.trim() === '' ? null : parseNumber(raw))
        const min = num(minGb)
        const max = num(maxGb)
        const per = num(price)
        for (const [label, v, hi] of [
            ['حداقل حجم', min, 100000],
            ['حداکثر حجم', max, 100000],
            ['قیمت هر گیگ', per, 100000000],
        ] as const) {
            if (v !== null && (!Number.isFinite(v) || v <= 0 || v > hi)) {
                toast.error(`«${label}» باید عددی بزرگ‌تر از صفر و حداکثر ${fa(hi)} باشد`)
                return
            }
        }
        if (min !== null && max !== null && min > max) {
            toast.error('حداقل حجم نمی‌تواند از حداکثر بیشتر باشد')
            return
        }
        try {
            setSaving(true)
            const result = await resellerAPI.saveSettings({
                card_number: digits || null,
                card_holder: holderText || null,
                min_gb: min,
                max_gb: max,
                price_per_gb: per,
            })
            onSaved(result.settings)
            setCard(text(result.settings.card_number))
            toast.success('تنظیمات شارژ ذخیره شد')
        } catch (err) {
            toast.error(failure(err, 'ذخیره‌ی تنظیمات انجام نشد'))
        } finally {
            setSaving(false)
        }
    }

    const missing = !settings.card_number || !settings.price_per_gb
    return (
        <SectionCard
            title="تنظیمات شارژ از ربات"
            subtitle="این تنظیمات در ربات اختصاصی خودتان اعمال می‌شود، نه ربات MIT"
            action={
                bot.username ? (
                    <Chip tone={bot.enabled ? 'ok' : 'muted'}>
                        <bdi dir="ltr">@{bot.username}</bdi>
                        {bot.enabled ? ' · فعال' : ' · خاموش'}
                    </Chip>
                ) : (
                    <Chip tone="muted">ربات اختصاصی ندارید</Chip>
                )
            }
        >
            <div className="space-y-4">
                {!bot.username && (
                    <p className="pf-caption rounded-lg bg-muted px-3 py-2 text-muted-foreground">
                        ربات اختصاصی را مدیر سیستم برایتان راه می‌اندازد. تا آن زمان ادمین‌هایتان از ربات MIT شارژ می‌کنند و این بخش اثری ندارد، اما می‌توانید از الان آن را آماده کنید.
                    </p>
                )}
                {bot.username && missing && (
                    <p className="pf-caption rounded-lg bg-amber-500/10 px-3 py-2 text-amber-700 dark:text-amber-400">
                        برای اینکه ادمین‌ها بتوانند در ربات شارژ بخرند، شماره کارت و قیمت هر گیگ را پر کنید.
                    </p>
                )}
                <div className="grid gap-4 sm:grid-cols-2">
                    <Field id="rs-card" label="شماره کارت" hint="۱۲ تا ۱۹ رقم؛ به ادمین‌ها برای کارت‌به‌کارت نشان داده می‌شود.">
                        <Input id="rs-card" dir="ltr" inputMode="numeric" autoComplete="off" className="font-mono" value={card} onChange={(e) => setCard(e.target.value)} />
                    </Field>
                    <Field id="rs-holder" label="نام صاحب کارت">
                        <Input id="rs-holder" autoComplete="off" maxLength={60} value={holder} onChange={(e) => setHolder(e.target.value)} />
                    </Field>
                    <Field id="rs-min" label="حداقل حجم هر خرید (گیگ)">
                        <Input id="rs-min" dir="ltr" inputMode="decimal" autoComplete="off" value={minGb} onChange={(e) => setMinGb(e.target.value)} />
                    </Field>
                    <Field id="rs-max" label="حداکثر حجم هر خرید (گیگ)">
                        <Input id="rs-max" dir="ltr" inputMode="decimal" autoComplete="off" value={maxGb} onChange={(e) => setMaxGb(e.target.value)} />
                    </Field>
                    <Field id="rs-price" label="قیمت هر گیگ (تومان)" hint="قیمتی که ادمین‌های شما در ربات شما می‌پردازند.">
                        <Input id="rs-price" dir="ltr" inputMode="decimal" autoComplete="off" value={price} onChange={(e) => setPrice(e.target.value)} />
                    </Field>
                </div>
                <Button onClick={save} disabled={saving}>
                    {saving && <Loader2 className="me-2 h-4 w-4 animate-spin" />}
                    ذخیره‌ی تنظیمات
                </Button>
            </div>
        </SectionCard>
    )
}
