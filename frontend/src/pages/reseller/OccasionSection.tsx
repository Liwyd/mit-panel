import { useState } from 'react'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { resellerAPI } from '@/lib/api'
import type { Branding } from '@/lib/brand'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import type { ResellerSettings } from '@/types'
import { SectionCard } from '../profit/parts'
import { Switch } from '../bots/common'
import { faDateTime, toTehranInput } from './format'
import { Chip, failure } from './parts'

// Iran has no daylight saving since 2022, so Tehran time is a fixed +03:30.
const TEHRAN = '+03:30'

export function OccasionSection({
    settings,
    branding,
    onSaved,
    onBranding,
}: {
    settings: ResellerSettings
    branding: Branding
    onSaved: (settings: ResellerSettings) => void
    onBranding: (branding: Branding) => void
}) {
    const [enabled, setEnabled] = useState(settings.bf_enabled)
    const [endsAt, setEndsAt] = useState(toTehranInput(settings.bf_ends_at))
    const [saving, setSaving] = useState(false)

    const saved = toTehranInput(settings.bf_ends_at)
    const dirty = enabled !== settings.bf_enabled || endsAt !== saved
    const live = branding.bf.enabled
    const expired = settings.bf_enabled && !live

    const save = async () => {
        if (enabled) {
            if (!endsAt) {
                toast.error('برای روشن کردن مناسبت، زمان پایان را انتخاب کنید')
                return
            }
            if (Date.parse(`${endsAt}:00${TEHRAN}`) <= Date.now()) {
                toast.error('زمان پایان باید در آینده باشد')
                return
            }
        }
        try {
            setSaving(true)
            const result = await resellerAPI.saveSettings({
                bf_enabled: enabled,
                // A time without a zone is read as Tehran time by the server.
                bf_ends_at: endsAt || null,
            })
            onSaved(result.settings)
            onBranding(result.branding)
            toast.success(enabled ? 'مناسبت روشن شد' : 'مناسبت خاموش شد')
        } catch (err) {
            toast.error(failure(err, 'ذخیره‌ی مناسبت انجام نشد'))
        } finally {
            setSaving(false)
        }
    }

    return (
        <SectionCard
            title="مناسبت (بلک‌فرایدی)"
            subtitle="تم تیره و شمارش معکوس مناسبت، فقط در پنل ادمین‌های شما"
            action={
                live ? (
                    <Chip tone="ok">روشن تا {faDateTime(branding.bf.ends_at)}</Chip>
                ) : expired ? (
                    <Chip tone="muted">پایان یافته</Chip>
                ) : (
                    <Chip tone="muted">خاموش</Chip>
                )
            }
        >
            <div className="space-y-4">
                <Switch
                    checked={enabled}
                    onChange={setEnabled}
                    label="مناسبت روشن باشد"
                    hint="با روشن بودنش، پنل ادمین‌هایتان تیره می‌شود و شمارش معکوس تا پایان مناسبت دیده می‌شود. مناسبت MIT به آن‌ها نشان داده نمی‌شود."
                />
                <div className="space-y-1.5">
                    <Label htmlFor="rs-bf-end" className="pf-body font-bold">
                        زمان پایان
                    </Label>
                    <Input
                        id="rs-bf-end"
                        type="datetime-local"
                        dir="ltr"
                        className="max-w-xs"
                        value={endsAt}
                        onChange={(e) => setEndsAt(e.target.value)}
                    />
                    <p className="pf-caption text-muted-foreground">به وقت تهران. با رسیدن این زمان، مناسبت خودکار خاموش می‌شود.</p>
                </div>
                <Button onClick={save} disabled={!dirty || saving}>
                    {saving && <Loader2 className="me-2 h-4 w-4 animate-spin" />}
                    ذخیره
                </Button>
            </div>
        </SectionCard>
    )
}
