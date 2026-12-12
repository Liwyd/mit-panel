import { EventsPanel } from '../EventsPanel'
import type { TabProps } from '../tabTypes'

export function EventsTab({ detail, servers }: TabProps) {
    return <EventsPanel servers={servers} serverId={detail.id} title={`رویدادهای ${detail.name}`} />
}
