import type { MonEvent, MonRange, MonServerDetail, MonTopProcess } from '@/types'

/** What every tab of the server page receives. */
export interface TabProps {
    detail: MonServerDetail
    range: MonRange
    /** The server's events (active and resolved), used for chart markers. */
    events: MonEvent[] | null
    servers: { id: number; name: string }[]
    /** Refetch the server detail (after an ack or a saved config). */
    onChanged: () => void
}

/** The top-process snapshot, whichever shape the API used. Never includes command lines. */
export function topProcessesOf(detail: MonServerDetail): MonTopProcess[] {
    const top = detail.top
    if (!top) return []
    const list = Array.isArray(top) ? top : top.processes ?? []
    return list.map((p) => ({
        pid: p.pid,
        name: p.name,
        cpu_pct: p.cpu_pct ?? null,
        rss: p.rss ?? null,
        uptime_s: p.uptime_s ?? null,
        container: p.container ?? null,
    }))
}

/** RAM used as a percentage of total, from the total and the available figure. */
export function memUsedPct(total: number | null | undefined, avail: number | null | undefined): number | null {
    if (total === null || total === undefined || avail === null || avail === undefined || total <= 0) return null
    return Math.max(0, Math.min(100, (1 - avail / total) * 100))
}

export function diskUsedPct(total: number | null | undefined, used: number | null | undefined): number | null {
    if (total === null || total === undefined || used === null || used === undefined || total <= 0) return null
    return Math.max(0, Math.min(100, (used / total) * 100))
}
