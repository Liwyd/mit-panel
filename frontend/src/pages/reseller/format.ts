import { fa, faDec } from '../profit/format'

/**
 * Formatting for the reseller («نماینده») pages. Persian digits throughout,
 * Persian (Jalali) dates in Tehran time, whatever zone the browser is in.
 */

const GB = 1024 ** 3

export const DASH = '—'

/** 1610612736 -> ۱٫۵ (the unit is printed beside it). */
export function gbOf(bytes: number | null | undefined): string {
    if (bytes === null || bytes === undefined || !Number.isFinite(bytes)) return DASH
    return faDec(Math.round((Math.max(bytes, 0) / GB) * 100) / 100)
}

const dateFormat = new Intl.DateTimeFormat('fa-IR', { dateStyle: 'medium', timeZone: 'Asia/Tehran' })
const dateTimeFormat = new Intl.DateTimeFormat('fa-IR', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Tehran' })

/** An ISO string from the server; one without an offset is UTC (what SQLite stores). */
export function parseServerDate(value: string | null | undefined): Date | null {
    if (!value) return null
    const iso = /[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value.replace(' ', 'T')}Z`
    const date = new Date(iso)
    return Number.isNaN(date.getTime()) ? null : date
}

export function faDate(value: string | null | undefined): string {
    const date = parseServerDate(value)
    return date ? dateFormat.format(date) : DASH
}

export function faDateTime(value: string | null | undefined): string {
    const date = parseServerDate(value)
    return date ? dateTimeFormat.format(date) : DASH
}

/** "۳ ساعت پیش", for a last-activity column. */
export function faAgo(value: string | null | undefined): string {
    const date = parseServerDate(value)
    if (!date) return 'بدون فعالیت'
    const minutes = Math.floor((Date.now() - date.getTime()) / 60000)
    if (minutes < 1) return 'همین حالا'
    if (minutes < 60) return `${fa(minutes)} دقیقه پیش`
    const hours = Math.floor(minutes / 60)
    if (hours < 24) return `${fa(hours)} ساعت پیش`
    const days = Math.floor(hours / 24)
    if (days < 60) return `${fa(days)} روز پیش`
    return faDate(value)
}

/** A `datetime-local` value (no zone) for an instant, read in Tehran time. */
export function toTehranInput(value: string | null | undefined): string {
    const date = parseServerDate(value)
    if (!date) return ''
    const parts = Object.fromEntries(
        new Intl.DateTimeFormat('en-GB', {
            timeZone: 'Asia/Tehran',
            year: 'numeric',
            month: '2-digit',
            day: '2-digit',
            hour: '2-digit',
            minute: '2-digit',
            hourCycle: 'h23',
        })
            .formatToParts(date)
            .map((p) => [p.type, p.value])
    )
    return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`
}

const PASSWORD_ALPHABET = 'abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789'

/** 14 random characters with at least one letter and one digit (the server's rule needs both). */
export function generatePassword(length = 14): string {
    const pick = (set: string) => set[crypto.getRandomValues(new Uint32Array(1))[0] % set.length]
    const chars = Array.from({ length }, () => pick(PASSWORD_ALPHABET))
    chars[0] = pick('abcdefghijkmnpqrstuvwxyz')
    chars[1] = pick('23456789')
    // Shuffle so the guaranteed two are not always first.
    for (let i = chars.length - 1; i > 0; i--) {
        const j = crypto.getRandomValues(new Uint32Array(1))[0] % (i + 1)
        ;[chars[i], chars[j]] = [chars[j], chars[i]]
    }
    return chars.join('')
}

/** Copies text; true when it worked. Plain-http panels have no async clipboard, so fall back. */
export async function copyText(text: string): Promise<boolean> {
    try {
        if (navigator.clipboard && window.isSecureContext) {
            await navigator.clipboard.writeText(text)
            return true
        }
    } catch {
        // Fall through to the legacy path.
    }
    try {
        const field = document.createElement('textarea')
        field.value = text
        field.setAttribute('readonly', '')
        field.style.position = 'fixed'
        field.style.opacity = '0'
        document.body.appendChild(field)
        field.select()
        const ok = document.execCommand('copy')
        document.body.removeChild(field)
        return ok
    } catch {
        return false
    }
}
