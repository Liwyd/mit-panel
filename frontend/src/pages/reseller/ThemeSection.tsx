import { useEffect, useState } from 'react'
import { Check, Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { resellerAPI } from '@/lib/api'
import { BRAND_THEMES, previewTheme, updateOwnBranding, type BrandTheme, type Branding } from '@/lib/brand'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import type { ResellerSettings } from '@/types'
import { SectionCard } from '../profit/parts'
import { failure, useIsDark } from './parts'

const LABELS: Record<BrandTheme, string> = {
    purple: 'بنفش',
    green: 'سبز',
    blue: 'آبی',
    gray: 'خاکستری',
}

// The primary of each theme in light and dark, as globals.css defines them.
const SWATCH: Record<BrandTheme, { light: string; dark: string }> = {
    purple: { light: 'hsl(262 60% 54%)', dark: 'hsl(263 52% 60%)' },
    green: { light: 'hsl(152 62% 31%)', dark: 'hsl(152 44% 44%)' },
    blue: { light: 'hsl(217 80% 50%)', dark: 'hsl(218 66% 54%)' },
    gray: { light: 'hsl(220 10% 38%)', dark: 'hsl(220 12% 68%)' },
}

function asTheme(value: string): BrandTheme {
    return (BRAND_THEMES as readonly string[]).includes(value) ? (value as BrandTheme) : 'purple'
}

export function ThemeSection({
    theme,
    brandingEnabled = true,
    onSaved,
    onBranding,
}: {
    theme: string
    brandingEnabled?: boolean
    onSaved: (settings: ResellerSettings) => void
    onBranding: (branding: Branding) => void
}) {
    const saved = asTheme(theme)
    const [selected, setSelected] = useState<BrandTheme>(saved)
    const [saving, setSaving] = useState(false)
    const dark = useIsDark()

    // Choosing a colour repaints this page at once; leaving without saving puts
    // the saved one back.
    useEffect(() => () => previewTheme(null), [])

    const choose = (next: BrandTheme) => {
        setSelected(next)
        previewTheme(brandingEnabled && next !== saved ? next : null)
    }

    const save = async () => {
        try {
            setSaving(true)
            const result = await resellerAPI.saveSettings({ theme: selected })
            onSaved(result.settings)
            onBranding(result.branding)
            updateOwnBranding(result.branding, result.settings.branding_enabled)
            toast.success('رنگ برند ذخیره شد')
        } catch (err) {
            toast.error(failure(err, 'ذخیره‌ی رنگ انجام نشد'))
        } finally {
            setSaving(false)
        }
    }

    return (
        <SectionCard title="رنگ پنل" subtitle="رنگ دکمه‌ها و تأکیدها در پنل شما و ادمین‌هایتان">
            <div className="space-y-5">
                <div role="radiogroup" aria-label="رنگ پنل" className="flex flex-wrap gap-3">
                    {BRAND_THEMES.map((t) => {
                        const on = t === selected
                        return (
                            <button
                                key={t}
                                type="button"
                                role="radio"
                                aria-checked={on}
                                onClick={() => choose(t)}
                                disabled={!brandingEnabled}
                                className={cn(
                                    'group flex w-[4.5rem] flex-col items-center gap-2 rounded-xl p-2 text-xs font-bold outline-none transition-colors',
                                    'focus-visible:ring-2 focus-visible:ring-ring',
                                    on ? 'bg-muted' : 'hover:bg-muted/60'
                                )}
                            >
                                <span
                                    className={cn(
                                        'flex h-11 w-11 items-center justify-center rounded-full text-white ring-offset-2 ring-offset-card transition-shadow',
                                        on ? 'ring-2 ring-foreground' : 'ring-0'
                                    )}
                                    style={{ backgroundColor: dark ? SWATCH[t].dark : SWATCH[t].light }}
                                >
                                    {on && <Check className={cn('h-5 w-5', dark && (t === 'green' || t === 'gray') && 'text-neutral-900')} />}
                                </span>
                                {LABELS[t]}
                            </button>
                        )
                    })}
                </div>

                <div className="rounded-xl border border-dashed p-4">
                    <div className="pf-caption mb-3 text-muted-foreground">
                        {brandingEnabled ? 'پیش‌نمایش زنده؛ همین صفحه با رنگ انتخابی دیده می‌شود' : 'این رنگ برای زمانی ذخیره می‌شود که ورود با برند شما فعال باشد.'}
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                        <Button size="sm" type="button">
                            دکمه‌ی اصلی
                        </Button>
                        <Button size="sm" variant="outline" type="button">
                            دکمه‌ی ثانویه
                        </Button>
                        <Badge>برچسب</Badge>
                        <span className="h-1.5 w-28 overflow-hidden rounded-full bg-muted">
                            <span className="block h-full w-2/3 rounded-full bg-primary" />
                        </span>
                    </div>
                </div>

                <Button onClick={save} disabled={!brandingEnabled || saving || selected === saved}>
                    {saving && <Loader2 className="me-2 h-4 w-4 animate-spin" />}
                    ذخیره‌ی رنگ
                </Button>
            </div>
        </SectionCard>
    )
}
