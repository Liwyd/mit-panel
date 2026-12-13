import { loginLinkFor } from '@/lib/brand'
import { SectionCard } from '../profit/parts'
import { CopyRow } from './parts'

/** The address to give members: the login page in the reseller's brand. */
export function LoginLinkSection({ slug, otherLinks }: { slug: string; otherLinks: string[] }) {
    const link = loginLinkFor(slug)
    const extra = otherLinks.filter((l) => l !== link)
    return (
        <SectionCard title="لینک ورود ادمین‌ها" subtitle="صفحه‌ی ورود با لوگو، نام و رنگ شما باز می‌شود">
            <div className="space-y-3">
                <CopyRow label="لینک ورود" value={link} />
                {extra.map((l) => (
                    <CopyRow key={l} label="لینک ورود (آدرس دیگر)" value={l} />
                ))}
                <p className="pf-caption text-muted-foreground">
                    این لینک را به ادمین‌هایتان بدهید. ورود از خود صفحه‌ی ورود پنل هم کار می‌کند، اما فقط با این لینک برند شما پیش از ورود دیده می‌شود.
                </p>
            </div>
        </SectionCard>
    )
}
