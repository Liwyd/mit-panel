import { useRef, useState } from 'react'
import { ImagePlus, Loader2, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { resellerAPI } from '@/lib/api'
import { brandLogoSrc, updateOwnBranding, type Branding } from '@/lib/brand'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import type { ResellerSettings } from '@/types'
import { SectionCard } from '../profit/parts'
import { failure } from './parts'

const MAX_LOGO_BYTES = 512 * 1024
const LOGO_TYPES = ['image/png', 'image/jpeg', 'image/webp']
const NAME_MAX = 40

export function BrandSection({
    brandName,
    branding,
    replaces,
    onSaved,
    onBranding,
}: {
    brandName: string
    branding: Branding
    /** Whose brand this one stands in for. */
    replaces: string
    onSaved: (settings: ResellerSettings) => void
    onBranding: (branding: Branding) => void
}) {
    const [name, setName] = useState(brandName)
    const [saving, setSaving] = useState(false)
    const [busyLogo, setBusyLogo] = useState(false)
    const fileInput = useRef<HTMLInputElement>(null)
    const src = brandLogoSrc(branding)
    const [failedSrc, setFailedSrc] = useState<string | null>(null)

    const trimmed = name.trim()
    const dirty = trimmed !== brandName
    const invalid = trimmed.length === 0 || trimmed.length > NAME_MAX || /[<>]/.test(trimmed)

    const saveName = async () => {
        if (invalid) {
            toast.error(`نام برند باید ۱ تا ${NAME_MAX} نویسه باشد و < یا > نداشته باشد`)
            return
        }
        try {
            setSaving(true)
            const result = await resellerAPI.saveSettings({ brand_name: trimmed })
            onSaved(result.settings)
            onBranding(result.branding)
            updateOwnBranding(result.branding)
            setName(result.settings.brand_name)
            toast.success('نام برند ذخیره شد')
        } catch (err) {
            toast.error(failure(err, 'ذخیره‌ی نام برند انجام نشد'))
        } finally {
            setSaving(false)
        }
    }

    const upload = async (file: File | undefined) => {
        if (fileInput.current) fileInput.current.value = ''
        if (!file) return
        if (!LOGO_TYPES.includes(file.type)) {
            toast.error('فقط تصویر PNG، JPEG یا WebP پذیرفته می‌شود')
            return
        }
        if (file.size > MAX_LOGO_BYTES) {
            toast.error('حجم لوگو باید حداکثر ۵۱۲ کیلوبایت باشد')
            return
        }
        try {
            setBusyLogo(true)
            const next = await resellerAPI.uploadLogo(file)
            onBranding(next)
            updateOwnBranding(next)
            toast.success('لوگو ذخیره شد')
        } catch (err) {
            toast.error(failure(err, 'بارگذاری لوگو انجام نشد'))
        } finally {
            setBusyLogo(false)
        }
    }

    const remove = async () => {
        try {
            setBusyLogo(true)
            const next = await resellerAPI.deleteLogo()
            onBranding(next)
            updateOwnBranding(next)
            toast.success('لوگو حذف شد')
        } catch (err) {
            toast.error(failure(err, 'حذف لوگو انجام نشد'))
        } finally {
            setBusyLogo(false)
        }
    }

    return (
        <SectionCard title="برند" subtitle={`نام و لوگویی که ادمین‌هایتان به‌جای برند ${replaces} می‌بینند`}>
            <div className="space-y-5">
                <div className="space-y-1.5">
                    <Label htmlFor="rs-brand-name" className="pf-body font-bold">
                        نام برند
                    </Label>
                    <div className="flex gap-2">
                        <Input
                            id="rs-brand-name"
                            autoComplete="off"
                            maxLength={NAME_MAX}
                            value={name}
                            onChange={(e) => setName(e.target.value)}
                            onKeyDown={(e) => e.key === 'Enter' && dirty && saveName()}
                        />
                        <Button onClick={saveName} disabled={!dirty || saving} className="shrink-0">
                            {saving && <Loader2 className="me-2 h-4 w-4 animate-spin" />}
                            ذخیره
                        </Button>
                    </div>
                </div>

                <div className="space-y-2">
                    <Label className="pf-body font-bold">لوگو</Label>
                    <div className="flex items-center gap-4">
                        <div className="flex h-24 w-24 shrink-0 items-center justify-center overflow-hidden rounded-xl bg-white ring-1 ring-border">
                            {src && failedSrc !== src ? (
                                <img
                                    src={src}
                                    alt={`لوگوی ${branding.brand_name}`}
                                    className="h-full w-full object-contain p-1.5"
                                    onError={() => setFailedSrc(src)}
                                />
                            ) : (
                                <span className="pf-caption px-2 text-center text-neutral-500">بدون لوگو</span>
                            )}
                        </div>
                        <div className="min-w-0 space-y-2">
                            <div className="flex flex-wrap gap-2">
                                <Button variant="outline" size="sm" className="gap-1.5" disabled={busyLogo} onClick={() => fileInput.current?.click()}>
                                    {busyLogo ? <Loader2 className="h-4 w-4 animate-spin" /> : <ImagePlus className="h-4 w-4" />}
                                    {src ? 'تعویض لوگو' : 'بارگذاری لوگو'}
                                </Button>
                                {branding.has_logo && (
                                    <Button
                                        variant="ghost"
                                        size="sm"
                                        className="gap-1.5 text-destructive hover:text-destructive"
                                        disabled={busyLogo}
                                        onClick={remove}
                                    >
                                        <Trash2 className="h-4 w-4" />
                                        حذف
                                    </Button>
                                )}
                            </div>
                            <p className="pf-caption text-muted-foreground">
                                PNG، JPEG یا WebP، حداکثر ۵۱۲ کیلوبایت. تصویر مربع با زمینه‌ی شفاف بهترین نتیجه را می‌دهد.
                            </p>
                        </div>
                        <input
                            ref={fileInput}
                            type="file"
                            accept="image/png,image/jpeg,image/webp"
                            className="hidden"
                            onChange={(e) => upload(e.target.files?.[0])}
                        />
                    </div>
                </div>
            </div>
        </SectionCard>
    )
}
