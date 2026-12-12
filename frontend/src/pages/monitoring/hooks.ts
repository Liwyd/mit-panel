import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { monitoringAPI } from '@/lib/api'
import type { MonApiRange, MonHistory, MonRange } from '@/types'
import { MAX_SERIES, SLOW_POLL_MS } from './meta'

export interface AsyncOptions {
    /** Refetch every so often while the tab is visible; null/0 = only on key change. */
    intervalMs?: number | null
    enabled?: boolean
    /** While a new key loads, keep showing the previous key's data (dimmed). */
    keepPrevious?: boolean
}

export interface AsyncResult<T> {
    data: T | null
    error: string | null
    /** Nothing to show yet: the first answer for this key has not arrived. */
    loading: boolean
    /** `data` belongs to an earlier key. */
    stale: boolean
    /** Epoch ms of the last successful answer for this key. */
    updatedAt: number | null
    /** A manual reload is in flight. */
    refreshing: boolean
    reload: () => void
}

interface Good<T> {
    key: string
    data: T
    at: number
}

/**
 * Fetch on mount and whenever `key` changes, optionally poll, and never poll
 * while the page is hidden (a hidden tab catches up once on return). State is
 * only set from the promise callbacks, so a render never starts a request.
 */
export function useAsync<T>(fetcher: () => Promise<T>, key: string, options: AsyncOptions = {}): AsyncResult<T> {
    const { intervalMs = null, enabled = true, keepPrevious = false } = options
    const [good, setGood] = useState<Good<T> | null>(null)
    const [failure, setFailure] = useState<{ key: string; message: string; at: number } | null>(null)
    const [tick, setTick] = useState(0)
    const [requestedAt, setRequestedAt] = useState(0)
    const fetcherRef = useRef(fetcher)

    useEffect(() => {
        fetcherRef.current = fetcher
    })

    useEffect(() => {
        if (!enabled) return
        let cancelled = false
        let lastRun = 0
        const run = () => {
            lastRun = Date.now()
            fetcherRef
                .current()
                .then((data) => {
                    if (cancelled) return
                    setGood({ key, data, at: Date.now() })
                    setFailure(null)
                })
                .catch((error: unknown) => {
                    if (cancelled) return
                    setFailure({
                        key,
                        message: error instanceof Error ? error.message : 'خطای ناشناخته',
                        at: Date.now(),
                    })
                })
        }
        run()
        if (!intervalMs) {
            return () => {
                cancelled = true
            }
        }
        const timer = window.setInterval(() => {
            if (!document.hidden) run()
        }, intervalMs)
        const onVisible = () => {
            if (!document.hidden && Date.now() - lastRun >= intervalMs) run()
        }
        document.addEventListener('visibilitychange', onVisible)
        return () => {
            cancelled = true
            window.clearInterval(timer)
            document.removeEventListener('visibilitychange', onVisible)
        }
    }, [key, enabled, intervalMs, tick])

    const reload = useCallback(() => {
        setRequestedAt(Date.now())
        setTick((n) => n + 1)
    }, [])

    const own = good !== null && good.key === key
    const data = own ? good.data : keepPrevious && good ? good.data : null
    const failed = failure !== null && failure.key === key && (!own || failure.at > good.at)
    const settledAt = Math.max(good?.at ?? 0, failure?.at ?? 0)
    return {
        data,
        error: failed ? failure.message : null,
        loading: data === null && !failed,
        stale: data !== null && !own,
        updatedAt: own ? good.at : null,
        refreshing: requestedAt > settledAt,
        reload,
    }
}

// One shared clock for every relative time on screen.
const clockListeners = new Set<() => void>()
let clockNow = Date.now()
let clockTimer: number | undefined

function subscribeClock(listener: () => void): () => void {
    clockNow = Date.now()
    clockListeners.add(listener)
    if (clockTimer === undefined) {
        clockTimer = window.setInterval(() => {
            clockNow = Date.now()
            clockListeners.forEach((l) => l())
        }, 5000)
    }
    return () => {
        clockListeners.delete(listener)
        if (clockListeners.size === 0 && clockTimer !== undefined) {
            window.clearInterval(clockTimer)
            clockTimer = undefined
        }
    }
}

/** The current time, refreshed every 5 s for all subscribers at once. */
export function useNow(): number {
    return useSyncExternalStore(subscribeClock, () => clockNow)
}

/** The API range behind the page's range control («زنده» draws the last hour). */
export function apiRangeOf(range: MonRange): MonApiRange {
    return range === 'live' ? '1h' : range
}

/**
 * History for some servers and metrics, in requests of at most 8 series each.
 * Refetched when the range or the selection changes, and once a minute in
 * live mode; a stored range is not re-polled.
 */
export function useHistory(serverIds: number[], metrics: string[], range: MonRange, enabled = true) {
    const apiRange = apiRangeOf(range)
    const key = `${serverIds.join(',')}|${metrics.join(',')}|${apiRange}`
    const fetcher = useCallback(async (): Promise<MonHistory> => {
        const perChunk = Math.max(1, Math.floor(MAX_SERIES / Math.max(1, metrics.length)))
        const chunks: number[][] = []
        for (let i = 0; i < serverIds.length; i += perChunk) chunks.push(serverIds.slice(i, i + perChunk))
        const parts = (await Promise.all(chunks.map((ids) => monitoringAPI.history(ids, metrics, apiRange)))).filter(
            (part): part is MonHistory => !!part
        )
        const resolutions = parts.map((part) => part.res).filter((res) => res > 0)
        return {
            res: resolutions.length ? Math.min(...resolutions) : 0,
            from: parts[0]?.from ?? 0,
            to: parts[0]?.to ?? 0,
            series: parts.flatMap((part) => part.series ?? []),
        }
        // `key` already encodes serverIds, metrics and the range.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [key])
    return useAsync(fetcher, key, {
        intervalMs: range === 'live' ? SLOW_POLL_MS : null,
        enabled: enabled && serverIds.length > 0 && metrics.length > 0,
        keepPrevious: true,
    })
}
