import { useCallback, useMemo, useState } from 'react'
import { Navigate, useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { RefreshCw, ServerCog, Settings2 } from 'lucide-react'
import { monitoringAPI } from '@/lib/api'
import { PageLayout } from '@/components/PageLayout'
import { Button } from '@/components/ui/button'
import type { TsPoint } from '@/components/charts/TimeSeriesChart'
import type { MonFleet, MonRange } from '@/types'
import { ManageServersDialog } from './components/ManageServersDialog'
import { Quiet, SectionCard, SkeletonCard } from './profit/parts'
import { CertsCard } from './monitoring/CertsCard'
import { CompareChart } from './monitoring/CompareChart'
import { CompareTable } from './monitoring/CompareTable'
import { EventsPanel } from './monitoring/EventsPanel'
import { FleetSummary, matchesFilter, type FleetFilter } from './monitoring/FleetSummary'
import { GlobalSettingsDialog } from './monitoring/GlobalSettingsDialog'
import { ServerCards, type CardSpark } from './monitoring/ServerCards'
import { UpcomingRenewalsCard } from './monitoring/UpcomingRenewalsCard'
import { isServerTab, ServerDetail, type ServerTab } from './monitoring/ServerDetail'
import { clockTimeSeconds, fnum } from './monitoring/format'
import { useAsync, useHistory } from './monitoring/hooks'
import { isRange, LIVE_POLL_MS, SLOW_POLL_MS } from './monitoring/meta'
import { Banner, Empty, ErrorState, RangeControl, SeverityBadge } from './monitoring/parts'
import { pointsOf, windowOf } from './monitoring/series'
import NetworkOverheadPage from './NetworkOverheadPage'

/** Only the first servers get a card sparkline: one request per eight of them. */
const SPARK_LIMIT = 16

export function MonitoringPage() {
    const { serverId } = useParams()
    const navigate = useNavigate()
    const location = useLocation()
    const [params, setParams] = useSearchParams()
    const rangeParam = params.get('range')
    const range: MonRange = isRange(rangeParam) ? rangeParam : 'live'
    const tabParam = params.get('tab')
    const tab: ServerTab = isServerTab(tabParam) ? tabParam : 'overview'
    const openId = serverId !== undefined ? Number(serverId) : null

    const [filter, setFilter] = useState<FleetFilter>('all')
    const [selected, setSelected] = useState<number[]>([])
    const [manageOpen, setManageOpen] = useState(false)
    const [settingsOpen, setSettingsOpen] = useState(false)

    const listVisible = openId === null
    const pollMs = range === 'live' ? LIVE_POLL_MS : SLOW_POLL_MS
    // The fleet is polled only while the overview is on screen; the server page
    // reads it once, for names, and polls its own endpoint instead.
    const fleet = useAsync(() => monitoringAPI.fleet(), 'fleet', {
        intervalMs: listVisible ? pollMs : null,
        keepPrevious: true,
    })
    const data: MonFleet | null = fleet.data
    const servers = useMemo(() => data?.servers ?? [], [data])
    const names = useMemo(() => servers.map((s) => ({ id: s.id, name: s.name })), [servers])

    const setParam = useCallback(
        (key: string, value: string | null) => {
            setParams(
                (prev) => {
                    const next = new URLSearchParams(prev)
                    if (value === null) next.delete(key)
                    else next.set(key, value)
                    return next
                },
                { replace: true }
            )
        },
        [setParams]
    )

    const openServer = useCallback(
        (id: number) => {
            const next = new URLSearchParams(params)
            next.delete('tab')
            navigate({ pathname: `/monitoring/${id}`, search: next.toString() })
        },
        [navigate, params]
    )
    const openServerTab = useCallback(
        (id: number, nextTab: ServerTab) => {
            const next = new URLSearchParams(params)
            next.set('tab', nextTab)
            navigate({ pathname: `/monitoring/${id}`, search: next.toString() })
        },
        [navigate, params]
    )
    const backToList = useCallback(() => {
        const next = new URLSearchParams(params)
        next.delete('tab')
        navigate({ pathname: '/monitoring', search: next.toString() }, { replace: true, state: location.state })
    }, [location.state, navigate, params])

    const visible = useMemo(() => servers.filter((s) => matchesFilter(s, filter)), [servers, filter])
    const compareIds = useMemo(() => selected.filter((id) => servers.some((s) => s.id === id)), [selected, servers])

    const sparkIds = useMemo(() => servers.slice(0, SPARK_LIMIT).map((s) => s.id), [servers])
    const sparkHistory = useHistory(sparkIds, ['cpu'], range, listVisible)
    const sparks = useMemo(() => {
        const map = new Map<number, CardSpark>()
        const win = windowOf(sparkHistory.data)
        if (!win) return map
        for (const id of sparkIds) {
            const points: TsPoint[] = pointsOf(sparkHistory.data, id, 'cpu')
            if (points.length > 0) map.set(id, { points, ...win })
        }
        return map
    }, [sparkHistory.data, sparkIds])

    if (serverId !== undefined && !Number.isInteger(openId)) return <Navigate to="/monitoring" replace />
    if (openId === null && params.get('tab') === 'overhead') return <NetworkOverheadPage onBack={backToList} />

    const initial = data === null && !fleet.error
    const failedWhole = fleet.error !== null && data === null

    return (
        <PageLayout>
            <div dir="rtl" lang="fa" className="profit-page mx-auto w-full max-w-[1400px] space-y-5 p-4 md:space-y-6 md:p-6">
                <div className="flex flex-col gap-4 xl:flex-row xl:items-end xl:justify-between">
                    <div>
                        <h1 className="text-2xl font-black tracking-normal md:text-3xl">مانیتورینگ زیرساخت</h1>
                        <p className="pf-body text-muted-foreground">
                            وضعیت زنده‌ی سرورها، منابع، سرویس‌ها و گواهی‌ها؛ فقط مشاهده، بدون هیچ اقدام خودکار
                        </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2 sm:gap-3">
                        <RangeControl value={range} onChange={(r) => setParam('range', r === 'live' ? null : r)} />
                        <div className="pf-caption flex items-center gap-2 text-muted-foreground" aria-live="polite">
                            {fleet.updatedAt !== null ? (
                                <span>
                                    به‌روزرسانی: <bdi dir="ltr" className="tabular-nums">{clockTimeSeconds(fleet.updatedAt)}</bdi>
                                </span>
                            ) : (
                                <span>{fleet.error ? 'به‌روزرسانی نشده' : 'در حال بارگذاری…'}</span>
                            )}
                            <Button variant="ghost" size="icon" onClick={fleet.reload} aria-label="به‌روزرسانی" title="به‌روزرسانی" className="h-9 w-9">
                                <RefreshCw className={`h-4 w-4 ${fleet.refreshing ? 'animate-spin' : ''}`} />
                            </Button>
                        </div>
                        <Button variant="outline" onClick={() => setManageOpen(true)} className="gap-2">
                            <ServerCog className="h-4 w-4" />
                            مدیریت سرورها
                        </Button>
                        <Button variant={params.get('tab') === 'overhead' ? 'default' : 'outline'} onClick={() => setParam('tab', params.get('tab') === 'overhead' ? null : 'overhead')} className="gap-2">
                            تحلیل سربار شبکه
                        </Button>
                        <Button variant="outline" onClick={() => setSettingsOpen(true)} className="gap-2" title="آستانه‌ها، سطح پیام تلگرام و سکوت هشدارها">
                            <Settings2 className="h-4 w-4" />
                            تنظیمات هشدارها
                        </Button>
                    </div>
                </div>

                {fleet.error && data && (
                    <Banner tone="warn" action={<Button size="sm" variant="outline" onClick={fleet.reload}>تلاش دوباره</Button>}>
                        به‌روزرسانی ناموفق بود؛ آنچه می‌بینید آخرین داده‌ی دریافت‌شده است و زنده نیست.
                    </Banner>
                )}

                {failedWhole ? (
                    <SectionCard title="مانیتورینگ زیرساخت">
                        <ErrorState message={fleet.error} onRetry={fleet.reload} />
                    </SectionCard>
                ) : openId !== null ? (
                    <ServerDetail
                        key={openId}
                        serverId={openId}
                        range={range}
                        tab={tab}
                        onTab={(next) => setParam('tab', next === 'overview' ? null : next)}
                        servers={names}
                        onBack={backToList}
                    />
                ) : initial || !data ? (
                    <div className="space-y-5 md:space-y-6" aria-busy="true" aria-label="در حال بارگذاری">
                        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
                            {Array.from({ length: 10 }, (_, i) => (
                                <SkeletonCard key={i} compact height="6.5rem" />
                            ))}
                        </div>
                        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
                            {Array.from({ length: 3 }, (_, i) => (
                                <SkeletonCard key={i} height="17rem" />
                            ))}
                        </div>
                        <SkeletonCard height="20rem" />
                    </div>
                ) : (
                    <div className={`space-y-5 transition-opacity duration-150 md:space-y-6 ${fleet.stale ? 'opacity-60' : ''}`}>
                        <FleetSummary summary={data.summary} filter={filter} onFilter={setFilter} />
                        <UpcomingRenewalsCard servers={servers} onSaved={fleet.reload} />

                        {(data.node_alerts ?? []).length > 0 && (
                            <SectionCard title="هشدارهای بدون سرور" subtitle="نودهای مرزبان که به هیچ سرور پایش‌شده‌ای وصل نشده‌اند؛ در تب «تنظیمات» یک سرور می‌توانید آن‌ها را وصل کنید">
                                <ul className="divide-y divide-border">
                                    {(data.node_alerts ?? []).map((a, i) => (
                                        <li key={`${a.key ?? a.kind}-${i}`} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2.5">
                                            <SeverityBadge severity={a.severity} />
                                            <span className="pf-body font-bold">{a.title}</span>
                                            {a.text && <span className="pf-caption text-muted-foreground">{a.text}</span>}
                                            {a.key && <span className="pf-caption text-muted-foreground" dir="ltr">{a.key}</span>}
                                        </li>
                                    ))}
                                </ul>
                            </SectionCard>
                        )}

                        {servers.length === 0 ? (
                            <SectionCard title="سرورها">
                                <Empty>هنوز سروری اضافه نشده است.</Empty>
                                <div className="flex justify-center">
                                    <Button onClick={() => setManageOpen(true)} className="gap-2">
                                        <ServerCog className="h-4 w-4" />
                                        افزودن سرور
                                    </Button>
                                </div>
                            </SectionCard>
                        ) : visible.length === 0 ? (
                            <SectionCard title="سرورها">
                                <Quiet>سروری با این فیلتر وجود ندارد.</Quiet>
                                <div className="flex justify-center">
                                    <Button variant="outline" onClick={() => setFilter('all')}>
                                        نمایش همه
                                    </Button>
                                </div>
                            </SectionCard>
                        ) : (
                            <ServerCards servers={visible} sparks={sparks} onOpen={openServer} />
                        )}

                        {servers.length > 0 && (
                            <SectionCard
                                title="مقایسه‌ی سرورها"
                                subtitle={`${fnum(visible.length)} سرور؛ برای رسم نمودار مقایسه‌ای، ردیف‌ها را تیک بزنید (${fnum(compareIds.length)} انتخاب‌شده)`}
                                action={
                                    compareIds.length > 0 && (
                                        <Button variant="ghost" size="sm" onClick={() => setSelected([])}>
                                            پاک کردن انتخاب
                                        </Button>
                                    )
                                }
                            >
                                <div className="space-y-6">
                                    <CompareTable servers={visible} selected={compareIds} onSelect={setSelected} onOpen={openServer} />
                                    <div className="border-t border-border pt-5">
                                        <CompareChart servers={servers} selected={compareIds} range={range} />
                                    </div>
                                </div>
                            </SectionCard>
                        )}

                        <div className="grid items-start gap-5 md:gap-6 xl:grid-cols-3">
                            <div className="xl:col-span-2">
                                <EventsPanel servers={names} />
                            </div>
                            <CertsCard onOpenServer={(id) => openServerTab(id, 'certs')} />
                        </div>
                    </div>
                )}
            </div>

            <ManageServersDialog isOpen={manageOpen} onClose={() => setManageOpen(false)} onChanged={fleet.reload} />
            <GlobalSettingsDialog open={settingsOpen} onOpenChange={setSettingsOpen} servers={names} />
        </PageLayout>
    )
}
