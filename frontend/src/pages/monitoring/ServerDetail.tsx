import { useMemo, useState } from 'react'
import { ArrowRight, RefreshCw, Wallet } from 'lucide-react'
import { monitoringAPI } from '@/lib/api'
import { Button } from '@/components/ui/button'
import type { MonRange } from '@/types'
import { Num, SkeletonCard } from '../profit/parts'
import { minutesSince } from './format'
import { useAsync, useNow } from './hooks'
import { LIVE_POLL_MS, SLOW_POLL_MS } from './meta'
import { ErrorState, Rel, StaleBanner, StatusDot, StatusLabel, Tabs, type TabDef } from './parts'
import { CertsTab } from './tabs/CertsTab'
import { CpuTab } from './tabs/CpuTab'
import { DiskTab } from './tabs/DiskTab'
import { DockerTab } from './tabs/DockerTab'
import { EventsTab } from './tabs/EventsTab'
import { MemoryTab } from './tabs/MemoryTab'
import { NetworkTab } from './tabs/NetworkTab'
import { OverviewTab } from './tabs/OverviewTab'
import { ProcessesTab } from './tabs/ProcessesTab'
import { SettingsTab } from './tabs/SettingsTab'
import { SystemTab } from './tabs/SystemTab'
import type { TabProps } from './tabTypes'
import { RenewalDialog } from './RenewalDialog'
import { renewalStatusLabel } from '@/lib/renewal-format'

export type ServerTab =
    | 'overview'
    | 'cpu'
    | 'memory'
    | 'disk'
    | 'network'
    | 'processes'
    | 'docker'
    | 'certs'
    | 'events'
    | 'system'
    | 'settings'

const TAB_LABELS: [ServerTab, string][] = [
    ['overview', 'نمای کلی'],
    ['cpu', 'CPU'],
    ['memory', 'حافظه'],
    ['disk', 'دیسک'],
    ['network', 'شبکه'],
    ['processes', 'پردازه‌ها'],
    ['docker', 'Docker و سرویس‌ها'],
    ['certs', 'گواهی‌ها'],
    ['events', 'رویدادها'],
    ['system', 'اطلاعات سیستم'],
    ['settings', 'تنظیمات'],
]

export function isServerTab(value: string | null): value is ServerTab {
    return TAB_LABELS.some(([key]) => key === value)
}

/** Tabs whose charts draw event markers need the server's events. */
const CHART_TABS: ServerTab[] = ['cpu', 'memory', 'disk', 'network']

const TAB_VIEWS: Record<ServerTab, (props: TabProps) => React.JSX.Element> = {
    overview: OverviewTab,
    cpu: CpuTab,
    memory: MemoryTab,
    disk: DiskTab,
    network: NetworkTab,
    processes: ProcessesTab,
    docker: DockerTab,
    certs: CertsTab,
    events: EventsTab,
    system: SystemTab,
    settings: SettingsTab,
}

export function ServerDetail({
    serverId,
    range,
    tab,
    onTab,
    servers,
    onBack,
}: {
    serverId: number
    range: MonRange
    tab: ServerTab
    onTab: (tab: ServerTab) => void
    servers: { id: number; name: string }[]
    onBack: () => void
}) {
    const now = useNow()
    const [renewalOpen, setRenewalOpen] = useState(false)
    const detail = useAsync(() => monitoringAPI.server(serverId), `server:${serverId}`, {
        intervalMs: range === 'live' ? LIVE_POLL_MS : SLOW_POLL_MS,
    })
    const events = useAsync(
        () => monitoringAPI.events({ server_id: serverId, status: 'all', limit: 200 }),
        `server-events:${serverId}`,
        { intervalMs: SLOW_POLL_MS, enabled: CHART_TABS.includes(tab) }
    )

    const data = detail.data
    const tabs = useMemo<TabDef<ServerTab>[]>(() => {
        const active = data?.events.filter((e) => e.resolved_at === null).length ?? 0
        return TAB_LABELS.map(([key, label]) => ({ key, label, badge: key === 'events' ? active : undefined }))
    }, [data])

    if (detail.error && !data) {
        return (
            <div className="space-y-4">
                <Button variant="ghost" onClick={onBack} className="gap-2">
                    <ArrowRight className="h-4 w-4" />
                    همه‌ی سرورها
                </Button>
                <ErrorState message={detail.error} onRetry={detail.reload} />
            </div>
        )
    }

    if (!data) {
        return (
            <div className="space-y-5" aria-busy="true" aria-label="در حال بارگذاری">
                <SkeletonCard height="5rem" compact />
                <SkeletonCard height="3rem" compact />
                <SkeletonCard height="20rem" />
            </div>
        )
    }

    const View = TAB_VIEWS[tab]
    const place = [data.role, data.location].filter(Boolean).join(' · ')

    return (
        <div className="space-y-5 md:space-y-6">
            <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex min-w-0 items-center gap-3">
                    <Button variant="ghost" size="icon" onClick={onBack} aria-label="بازگشت به همه‌ی سرورها" title="همه‌ی سرورها">
                        <ArrowRight className="h-5 w-5" />
                    </Button>
                    <div className="min-w-0">
                        <div className="flex items-center gap-2.5">
                            <StatusDot status={data.status} />
                            <h2 className="truncate text-xl font-black md:text-2xl">{data.name}</h2>
                            <StatusLabel status={data.status} className="pf-body" />
                        </div>
                        <p className="pf-caption flex flex-wrap gap-x-2 text-muted-foreground">
                            {place && <span>{place}</span>}
                            <span>
                                آخرین ارتباط: {data.last_seen_at ? <Rel ts={data.last_seen_at} /> : 'هرگز'}
                            </span>
                            {data.agent_version && <Num>v{data.agent_version}</Num>}
                        </p>
                    </div>
                </div>
                <div className="flex flex-wrap gap-2">
                    <Button variant="outline" size="sm" onClick={() => setRenewalOpen(true)} className="gap-2">
                        <Wallet className="h-4 w-4" /> هزینه و تمدید
                        {data.renewal && data.renewal.status !== 'disabled' && <> · {renewalStatusLabel[data.renewal.status]}</>}
                    </Button>
                    <Button variant="outline" size="sm" onClick={detail.reload} className="gap-2" aria-label="به‌روزرسانی">
                        <RefreshCw className={`h-4 w-4 ${detail.refreshing ? 'animate-spin' : ''}`} />
                        به‌روزرسانی
                    </Button>
                </div>
            </div>

            <StaleBanner status={data.status} lastSeen={data.last_seen_at} minutes={minutesSince(data.last_seen_at, now)} />
            {detail.error && <p className="pf-caption text-destructive">به‌روزرسانی ناموفق بود؛ آخرین داده‌ی دریافت‌شده نمایش داده می‌شود.</p>}

            <Tabs tabs={tabs} value={tab} onChange={onTab} label="بخش‌های سرور" />
            <div role="tabpanel" id={`mon-panel-${tab}`} aria-labelledby={`mon-tab-${tab}`}>
                <View detail={data} range={range} events={events.data} servers={servers} onChanged={detail.reload} />
            </div>
            <RenewalDialog server={renewalOpen ? { id: data.id, name: data.name } : null} onClose={() => setRenewalOpen(false)} onSaved={detail.reload} />
        </div>
    )
}
