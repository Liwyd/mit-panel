import { useCallback, useEffect, useState } from 'react'
import { resellerAPI } from '@/lib/api'
import type { Branding } from '@/lib/brand'
import { PageLayout } from '@/components/PageLayout'
import { Button } from '@/components/ui/button'
import type { ResellerMe, ResellerSettings } from '@/types'
import { Quiet, SectionCard, SkeletonCard } from './profit/parts'
import { BotSettingsSection } from './reseller/BotSettingsSection'
import { BrandSection } from './reseller/BrandSection'
import { CodesSection } from './reseller/CodesSection'
import { InvoicesSection } from './reseller/InvoicesSection'
import { LoginLinkSection } from './reseller/LoginLinkSection'
import { OccasionSection } from './reseller/OccasionSection'
import { ThemeSection } from './reseller/ThemeSection'
import { failure } from './reseller/parts'

export function MyPanelPage() {
    const [me, setMe] = useState<ResellerMe | null>(null)
    const [failed, setFailed] = useState<string | null>(null)

    const [attempt, setAttempt] = useState(0)

    useEffect(() => {
        let live = true
        resellerAPI
            .me()
            .then((profile) => {
                if (!live) return
                setMe(profile)
                setFailed(null)
            })
            .catch((err) => live && setFailed(failure(err, 'بارگذاری پنل انجام نشد')))
        return () => {
            live = false
        }
    }, [attempt])

    // Each section saves on its own and hands back what the server now holds.
    const setSettings = useCallback(
        (settings: ResellerSettings) => setMe((prev) => (prev ? { ...prev, settings } : prev)),
        []
    )
    const setBranding = useCallback((branding: Branding) => setMe((prev) => (prev ? { ...prev, branding } : prev)), [])

    return (
        <PageLayout>
            <div dir="rtl" lang="fa" className="profit-page mx-auto w-full max-w-[1400px] space-y-5 p-4 md:space-y-6 md:p-6">
                <div>
                    <h1 className="text-2xl font-black tracking-normal md:text-3xl">مدیریت پنلم</h1>
                    <p className="pf-body text-muted-foreground">
                        برند، رنگ، ورود، شارژ از ربات، مناسبت و تخفیف‌های ادمین‌هایتان؛ و فاکتورهای هفتگی شما.
                    </p>
                </div>

                {failed && me === null ? (
                    <SectionCard title="پنل من">
                        <Quiet>{failed}</Quiet>
                        <div className="flex justify-center">
                            <Button variant="outline" onClick={() => setAttempt((n) => n + 1)}>
                                تلاش دوباره
                            </Button>
                        </div>
                    </SectionCard>
                ) : me === null ? (
                    <div className="grid gap-5 lg:grid-cols-2">
                        <SkeletonCard height="16rem" />
                        <SkeletonCard height="16rem" />
                    </div>
                ) : (
                    <>
                        <div className="grid items-start gap-5 md:gap-6 lg:grid-cols-2">
                            <BrandSection
                                brandName={me.settings.brand_name}
                                branding={me.branding}
                                onSaved={setSettings}
                                onBranding={setBranding}
                            />
                            <ThemeSection theme={me.settings.theme} onSaved={setSettings} onBranding={setBranding} />
                        </div>

                        <LoginLinkSection slug={me.reseller.slug} otherLinks={me.login_links} />

                        <div className="grid items-start gap-5 md:gap-6 lg:grid-cols-2">
                            <BotSettingsSection settings={me.settings} bot={me.bot} onSaved={setSettings} />
                            <OccasionSection settings={me.settings} branding={me.branding} onSaved={setSettings} onBranding={setBranding} />
                        </div>

                        <CodesSection />
                        <InvoicesSection />
                    </>
                )}
            </div>
        </PageLayout>
    )
}
