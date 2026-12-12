import type { DashboardData } from '@/types'

// The sub-admin dashboard payload, kept in localStorage per username so a
// reload paints the last list at once and refreshes it underneath. It holds
// the users' subscription links, which is why it is wiped on logout and on any
// 401 (see removeToken in auth.ts), only ever read back for the username it
// was saved under, and dropped once it is a week old.
const PREFIX = 'mit:dash:'
const VERSION = 1
const MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000
// Characters, not bytes: past this the JSON is not worth the blocking write,
// nor the share of the ~5MB origin quota it would eat.
const MAX_CHARS = 2 * 1024 * 1024

interface Stored {
    v: number
    savedAt: number
    data: DashboardData
}

function keyFor(owner: string): string {
    return PREFIX + owner
}

export function readPersistedDashboard(owner: string): DashboardData | null {
    try {
        const raw = localStorage.getItem(keyFor(owner))
        if (!raw) return null
        const stored = JSON.parse(raw) as Partial<Stored> | null
        if (
            !stored ||
            stored.v !== VERSION ||
            typeof stored.savedAt !== 'number' ||
            !stored.data ||
            Date.now() - stored.savedAt > MAX_AGE_MS
        ) {
            localStorage.removeItem(keyFor(owner))
            return null
        }
        return stored.data
    } catch {
        return null
    }
}

export function writePersistedDashboard(owner: string, data: DashboardData): void {
    try {
        const json = JSON.stringify({ v: VERSION, savedAt: Date.now(), data } satisfies Stored)
        if (json.length > MAX_CHARS) {
            // Too big to keep; an older, smaller copy must not linger either,
            // or the next reload would paint data that is long out of date.
            localStorage.removeItem(keyFor(owner))
            return
        }
        localStorage.setItem(keyFor(owner), json)
    } catch {
        // Storage full or unavailable (private mode): the in-memory copy still works.
    }
}

/** Remove every saved dashboard, or every one except `keepOwner`'s. */
export function clearPersistedDashboards(keepOwner?: string): void {
    try {
        const keep = keepOwner ? keyFor(keepOwner) : null
        const stale: string[] = []
        for (let i = 0; i < localStorage.length; i++) {
            const key = localStorage.key(i)
            if (key && key.startsWith(PREFIX) && key !== keep) stale.push(key)
        }
        stale.forEach((key) => localStorage.removeItem(key))
    } catch {
        // Nothing to clear when storage is unavailable.
    }
}
