import { useState } from 'react'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { resellerAPI } from '@/lib/api'
import type { Branding } from '@/lib/brand'
import { Button } from '@/components/ui/button'
import type { ResellerSettings } from '@/types'
import { SectionCard } from '../profit/parts'
import { Switch } from '../bots/common'
import { faDateTime } from './format'
import { Chip, failure } from './parts'

/**
 * One switch: do the main panel's occasions (themes and discounts such as
 * Christmas, Yalda or Black Friday) apply to this reseller's panel and bot too.
 * When they do, members see exactly what the main panel shows, and nothing of
 * it otherwise. The reseller sets no dates of their own any more.
 */
export function OccasionSection({
    settings,
    onSaved,
    onBranding,
}: {
    settings: ResellerSettings
    onSaved: (settings: ResellerSettings) => void
    onBranding: (branding: Branding) => void
}) {
    const [enabled, setEnabled] = useState(settings.inherit_occasions)
    const [saving, setSaving] = useState(false)

    const dirty = enabled !== settings.inherit_occasions
    const main = settings.main_occasion

    const save = async () => {
        try {
            setSaving(true)
            const result = await resellerAPI.saveSettings({ inherit_occasions: enabled })
            onSaved(result.settings)
            onBranding(result.branding)
            toast.success(enabled ? 'مناسبت‌های تخفیفی روی پنل شما اعمال می‌شود' : 'مناسبت‌های تخفیفی روی پنل شما اعمال نمی‌شود')
        } catch (err) {
            toast.error(failure(err, 'ذخیره‌ی تنظیم انجام نشد'))
        } finally {
            setSaving(false)
        }
    }

    return (
        <SectionCard
            title="مناسبت‌های تخفیفی"
            action={
                main?.active ? (
                    <Chip tone="ok">اکنون یک مناسبت فعال است{main.ends_at ? ` تا ${faDateTime(main.ends_at)}` : ''}</Chip>
                ) : undefined
            }
        >
            <div className="space-y-4">
                <Switch
                    checked={enabled}
                    onChange={setEnabled}
                    label="آیا می‌خواهید مناسبت‌های تخفیفی روی پنل شما هم اعمال شود؟"
                    hint="تم‌ها و تخفیف‌های مناسبتی مثل کریسمس، شب یلدا یا بلک فرایدی، اگر در پنل اصلی MIT VPN فعال باشند، برای پنل و ربات شما هم اعمال می‌شوند."
                />
                <Button onClick={save} disabled={!dirty || saving}>
                    {saving && <Loader2 className="me-2 h-4 w-4 animate-spin" />}
                    ذخیره
                </Button>
            </div>
        </SectionCard>
    )
}
