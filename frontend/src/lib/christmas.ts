import { useEffect, useSyncExternalStore } from 'react'
import { settingsAPI } from '@/lib/api'

// This setting belongs to the whole panel, including reseller addresses.
let enabled = false
let generation = 0
const listeners = new Set<() => void>()

function subscribe(listener: () => void) {
    listeners.add(listener)
    return () => { listeners.delete(listener) }
}

export async function refreshChristmas() {
    const request = ++generation
    try {
        const branding = await settingsAPI.getBranding()
        if (request !== generation) return
        const next = branding.christmas_enabled === true
        if (next === enabled) return
        enabled = next
        document.documentElement.classList.toggle('christmas', enabled)
        listeners.forEach((listener) => listener())
    } catch {
        // Keep the last known setting while the API is unavailable.
    }
}

export function useChristmas() {
    return useSyncExternalStore(subscribe, () => enabled)
}

// Refresh open tabs after a settings change on another device.
export function useChristmasSettings() {
    useEffect(() => {
        void refreshChristmas()
        const refreshVisible = () => {
            if (document.visibilityState === 'visible') void refreshChristmas()
        }
        const timer = window.setInterval(refreshVisible, 60_000)
        document.addEventListener('visibilitychange', refreshVisible)
        window.addEventListener('focus', refreshVisible)
        return () => {
            window.clearInterval(timer)
            document.removeEventListener('visibilitychange', refreshVisible)
            window.removeEventListener('focus', refreshVisible)
        }
    }, [])
}
