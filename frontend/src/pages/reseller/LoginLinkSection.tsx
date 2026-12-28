import { loginLinkFor } from '@/lib/brand'
import { SectionCard } from '../profit/parts'
import { CopyRow } from './parts'

/** The address to give members: the login page in the reseller's brand. */
export function LoginLinkSection({ slug, otherLinks, brandingEnabled, mainLinks }: { slug: string; otherLinks: string[]; brandingEnabled: boolean; mainLinks: string[] }) {
    const link = loginLinkFor(slug)
    const extra = otherLinks.filter((l) => l !== link)
    return (
        <SectionCard title="لینک ورود ادمین‌ها" subtitle={brandingEnabled ? 'صفحه‌ی ورود با لوگو، نام و رنگ شما باز می‌شود' : 'ادمین‌ها می‌توانند از نشانی اصلی MIT با ظاهر استاندارد وارد شوند'}>
            <div className="space-y-3">
                {brandingEnabled ? <CopyRow label="لینک برند شما" value={link} /> : mainLinks.map((url) => <CopyRow key={url} label="نشانی اصلی MIT" value={url} />)}
                {extra.map((l) => (
                    <CopyRow key={l} label="لینک برند قدیمی (همچنان فعال)" value={l} />
                ))}
                <p className="pf-caption text-muted-foreground">
                    {brandingEnabled
                        ? 'این لینک را به ادمین‌هایتان بدهید. لینک‌های قبلی هم فعال می‌مانند.'
                        : 'ادمین‌ها با نشانی اصلی MIT وارد می‌شوند و ظاهر استاندارد MIT را می‌بینند. لینک‌های برند قبلی هم همچنان فعال می‌مانند.'}
                </p>
            </div>
        </SectionCard>
    )
}
