/** Helpers shared by the dashboard and its user list. */

import type { ClientsOutput } from '@/types'

/** Enabled users with a finite allowance or expiry approaching its limit. */
export function isExpiringSoon(user: ClientsOutput, now = Date.now()): boolean {
    if (!user.status || user.on_hold) return false
    const remainingBytes = user.data_limit > 0 ? user.data_limit - user.used_data : null
    // The dashboard API exposes expiry_date_unix in milliseconds.
    const remainingMs = user.expiry_date_unix ? user.expiry_date_unix - now : null
    // An exhausted allowance or elapsed expiry makes the account inactive.
    if ((remainingBytes !== null && remainingBytes <= 0) || (remainingMs !== null && remainingMs <= 0)) return false
    return (remainingBytes !== null && remainingBytes < 5 * 1024 ** 3) ||
        (remainingMs !== null && remainingMs < 3 * 24 * 60 * 60 * 1000)
}

export function buildSubUrl(subUrl?: string, subId?: string) {
    if (!subUrl || !subId) return ''

    if (subId.startsWith('http://') || subId.startsWith('https://')) {
        return subId
    }

    const cleanBase = subUrl.replace(/\/+$/, '')
    const cleanId = subId.replace(/^\/+/, '')

    return `${cleanBase}/${cleanId}`
}

export function lastOnlineInfo(onlineAt?: string | null): { online: boolean; text: string } {
    if (!onlineAt) return { online: false, text: 'Never online' }
    const iso = /[zZ]|[+-]\d\d:?\d\d$/.test(onlineAt) ? onlineAt : onlineAt + 'Z'
    const t = new Date(iso).getTime()
    if (isNaN(t)) return { online: false, text: '—' }
    const diff = Date.now() - t
    if (diff < 60000) return { online: true, text: 'Online' }
    const m = Math.floor(diff / 60000)
    if (m < 60) return { online: false, text: `${m}m ago` }
    const h = Math.floor(m / 60)
    if (h < 24) return { online: false, text: `${h}h ago` }
    const d = Math.floor(h / 24)
    return { online: false, text: `${d}d ago` }
}
