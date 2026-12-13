import { useState } from 'react'
import { brandLogoSrc, useBrand, type Branding } from '@/lib/brand'
import { cn } from '@/lib/utils'

/**
 * A reseller's logo in a small fixed box. The tile behind it is white so a
 * logo drawn for a light page stays readable in the dark theme too; without a
 * logo (or if it fails to load) the brand's first letter stands in.
 */
export function BrandLogo({ branding, className }: { branding: Branding; className?: string }) {
    const src = brandLogoSrc(branding)
    // The address that failed, so a freshly uploaded logo gets its own chance.
    const [failedSrc, setFailedSrc] = useState<string | null>(null)
    const box = cn('h-9 w-9 shrink-0 rounded-lg', className)
    if (!src || failedSrc === src) {
        return (
            <span
                className={cn(box, 'flex items-center justify-center bg-primary text-sm font-black text-primary-foreground')}
                aria-hidden="true"
            >
                {Array.from(branding.brand_name)[0] ?? '?'}
            </span>
        )
    }
    return (
        <img
            src={src}
            alt=""
            className={cn(box, 'bg-white object-contain p-0.5 ring-1 ring-border')}
            draggable={false}
            onError={() => setFailedSrc(src)}
        />
    )
}

/**
 * The name shown in the mobile headers: the reseller's logo and name for a
 * reseller and their members, and the unchanged "MIT Panel" text for everyone
 * else.
 */
export function BrandName({ className }: { className?: string }) {
    const { branding } = useBrand()
    if (!branding) return <span className={className}>MIT Panel</span>
    return (
        <span className={cn('flex min-w-0 items-center gap-2', className)}>
            <BrandLogo branding={branding} className="h-8 w-8" />
            <span className="truncate" dir="auto">
                {branding.brand_name}
            </span>
        </span>
    )
}

/** Top of the desktop sidebar; nothing at all for an unbranded session. */
export function BrandHeader() {
    const { branding } = useBrand()
    if (!branding) return null
    return (
        <div className="flex shrink-0 items-center gap-3 border-b px-4 py-4">
            <BrandLogo branding={branding} />
            <span className="min-w-0 truncate text-lg font-black leading-tight tracking-tight" dir="auto">
                {branding.brand_name}
            </span>
        </div>
    )
}
