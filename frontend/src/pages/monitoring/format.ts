/**
 * Number, unit and time formatting for the monitoring page. Every digit is
 * Persian (Intl `fa-IR`), like the rest of the app, and every clock is Tehran
 * time whatever zone the browser is in. A missing value is a dash, never "0".
 *
 * Network rates: the API's `net_*_bps` are BYTES per second (the same
 * convention as `disk_read_bps`); the page shows them as bits per second by
 * multiplying by 8 here, in one place (`bytesToBits`).
 */

export const DASH = '—'

const numberFormats = new Map<number, Intl.NumberFormat>()

/** 1234.5 -> ۱٬۲۳۴٫۵ with at most `digits` decimals (none padded). */
export function fnum(value: number, digits = 0): string {
    let format = numberFormats.get(digits)
    if (!format) {
        format = new Intl.NumberFormat('fa-IR', { maximumFractionDigits: digits, minimumFractionDigits: 0 })
        numberFormats.set(digits, format)
    }
    return format.format(value)
}

function isNum(value: number | null | undefined): value is number {
    return typeof value === 'number' && Number.isFinite(value)
}

/** The decimals a figure deserves: ۱۲۳ ، ۱۲٫۳ ، ۱٫۲۳. */
function smartDigits(value: number): number {
    const abs = Math.abs(value)
    return abs >= 100 ? 0 : abs >= 10 ? 1 : 2
}

function scaled(value: number, base: number, units: string[]): string {
    let size = Math.abs(value)
    let index = 0
    while (size >= base && index < units.length - 1) {
        size /= base
        index += 1
    }
    const sign = value < 0 ? '-' : ''
    return `${sign}${fnum(size, smartDigits(size))} ${units[index]}`
}

const BYTE_UNITS = ['B', 'KB', 'MB', 'GB', 'TB']

/** 1536 -> ۱٫۵ KB (1024 steps, B to TB). */
export function formatBytes(value: number | null | undefined): string {
    return isNum(value) ? scaled(value, 1024, BYTE_UNITS) : DASH
}

export function formatBytesPerSec(value: number | null | undefined): string {
    return isNum(value) ? `${scaled(value, 1024, BYTE_UNITS)}/s` : DASH
}

/** The API sends bytes per second; the page's default network unit is bits. */
export function bytesToBits(bytesPerSec: number): number {
    return bytesPerSec * 8
}

const BIT_UNITS = ['bps', 'Kbps', 'Mbps', 'Gbps', 'Tbps']

/** Input is bytes per second: 125000 -> ۱ Mbps (1000 steps, bps to Tbps). */
export function formatBitsPerSec(bytesPerSec: number | null | undefined): string {
    return isNum(bytesPerSec) ? scaled(bytesToBits(bytesPerSec), 1000, BIT_UNITS) : DASH
}

/** The throughput unit toggle of the network tab. */
export type RateUnit = 'mbps' | 'mbytes'

export const RATE_UNITS: { key: RateUnit; label: string }[] = [
    { key: 'mbps', label: 'Mbps' },
    { key: 'mbytes', label: 'MB/s' },
]

/** Bytes per second as a plain number in the chosen unit (chart values). */
export function rateValue(bytesPerSec: number, unit: RateUnit): number {
    return unit === 'mbps' ? (bytesPerSec * 8) / 1e6 : bytesPerSec / 1e6
}

export function formatRate(value: number | null | undefined, unit: RateUnit): string {
    return isNum(value) ? `${fnum(value, smartDigits(value))} ${unit === 'mbps' ? 'Mbps' : 'MB/s'}` : DASH
}

/** `value` is already 0-100. */
export function formatPercent(value: number | null | undefined, digits?: number): string {
    if (!isNum(value)) return DASH
    return `${fnum(value, digits ?? (Math.abs(value) < 10 ? 1 : 0))}٪`
}

export function formatCount(value: number | null | undefined): string {
    return isNum(value) ? fnum(value) : DASH
}

export function formatDecimal(value: number | null | undefined, digits = 2): string {
    return isNum(value) ? fnum(value, digits) : DASH
}

/** 93784 -> ۱ روز و ۲ ساعت. The two largest non-zero units. */
export function formatDuration(seconds: number | null | undefined): string {
    if (!isNum(seconds) || seconds < 0) return DASH
    const total = Math.round(seconds)
    if (total < 60) return `${fnum(total)} ثانیه`
    const days = Math.floor(total / 86400)
    const hours = Math.floor((total % 86400) / 3600)
    const minutes = Math.floor((total % 3600) / 60)
    const parts: string[] = []
    if (days) parts.push(`${fnum(days)} روز`)
    if (hours) parts.push(`${fnum(hours)} ساعت`)
    if (minutes && days === 0) parts.push(`${fnum(minutes)} دقیقه`)
    return parts.slice(0, 2).join(' و ')
}

/**
 * An API timestamp as epoch milliseconds. Numbers are seconds (or already
 * milliseconds); an ISO string with no zone is UTC, as the panel stores it.
 */
export function toMs(ts: string | number | null | undefined): number | null {
    if (ts === null || ts === undefined || ts === '') return null
    if (typeof ts === 'number') return Number.isFinite(ts) ? (ts < 1e11 ? ts * 1000 : ts) : null
    const bare = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(ts)
    const parsed = Date.parse(bare ? `${ts.replace(' ', 'T')}Z` : ts)
    return Number.isNaN(parsed) ? null : parsed
}

/** «۳ دقیقه پیش». `now` is passed in so a re-render, not the clock, moves it. */
export function relativeTime(ts: string | number | null | undefined, now: number): string {
    const at = toMs(ts)
    if (at === null) return DASH
    const seconds = Math.max(0, Math.round((now - at) / 1000))
    if (seconds < 5) return 'همین الان'
    if (seconds < 60) return `${fnum(seconds)} ثانیه پیش`
    const minutes = Math.floor(seconds / 60)
    if (minutes < 60) return `${fnum(minutes)} دقیقه پیش`
    const hours = Math.floor(minutes / 60)
    if (hours < 48) return `${fnum(hours)} ساعت پیش`
    return `${fnum(Math.floor(hours / 24))} روز پیش`
}

/** «۳ دقیقه پیش» from a whole number of minutes (hours and days beyond two hours). */
export function agoText(minutes: number): string {
    if (minutes < 1) return 'کمتر از ۱ دقیقه پیش'
    if (minutes < 120) return `${fnum(minutes)} دقیقه پیش`
    const hours = Math.floor(minutes / 60)
    if (hours < 48) return `${fnum(hours)} ساعت پیش`
    return `${fnum(Math.floor(hours / 24))} روز پیش`
}

/** Minutes since a timestamp, rounded down; null when it is unknown. */
export function minutesSince(ts: string | number | null | undefined, now: number): number | null {
    const at = toMs(ts)
    return at === null ? null : Math.max(0, Math.floor((now - at) / 60000))
}

// --- Tehran clock and Jalali dates ------------------------------------------

const TZ = 'Asia/Tehran'
/** Iran has no daylight saving since 2022: a fixed +03:30. */
export const TEHRAN_OFFSET_MS = 3.5 * 3600 * 1000

const jalaliDay = new Intl.DateTimeFormat('fa-IR-u-ca-persian', { day: 'numeric', month: 'long', timeZone: TZ })
const jalaliFull = new Intl.DateTimeFormat('fa-IR-u-ca-persian', {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
    timeZone: TZ,
})
const gregorianFull = new Intl.DateTimeFormat('fa-IR-u-ca-gregory', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    timeZone: TZ,
})
const clockHm = new Intl.DateTimeFormat('fa-IR', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: TZ })
const clockHms = new Intl.DateTimeFormat('fa-IR', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
    timeZone: TZ,
})

/** ۲۱ آذر */
export function jalaliShort(ms: number): string {
    return jalaliDay.format(ms)
}

/** ۲۱ آذر ۱۴۰۵ */
export function jalaliDate(ts: string | number | null | undefined): string {
    const at = toMs(ts)
    return at === null ? DASH : jalaliFull.format(at)
}

/** ۲۰۲۶/۱۲/۱۲ */
export function gregorianDate(ts: string | number | null | undefined): string {
    const at = toMs(ts)
    return at === null ? DASH : gregorianFull.format(at)
}

/** ۱۴:۳۰ */
export function clockTime(ms: number): string {
    return clockHm.format(ms)
}

/** ۱۴:۳۰:۰۵ */
export function clockTimeSeconds(ms: number): string {
    return clockHms.format(ms)
}

/** ۲۱ آذر ۱۴۰۵ ۱۴:۳۰, Tehran time. */
export function dateTime(ts: string | number | null | undefined): string {
    const at = toMs(ts)
    return at === null ? DASH : `${jalaliFull.format(at)} ${clockHm.format(at)}`
}

// --- Axis scales -------------------------------------------------------------

/** What a chart axis measures; it decides tick spacing and tick labels. */
export type UnitKind = 'percent' | 'bytes' | 'bytes_ps' | 'plain'

export interface NiceScale {
    min: number
    max: number
    ticks: number[]
}

function niceStep(raw: number): number {
    if (!(raw > 0)) return 1
    const power = Math.pow(10, Math.floor(Math.log10(raw)))
    const fraction = raw / power
    const nice = fraction <= 1 ? 1 : fraction <= 2 ? 2 : fraction <= 5 ? 5 : 10
    return nice * power
}

/** Ticks on round numbers in the axis's own unit (KB/MB/GB steps for bytes). */
export function niceScale(low: number, high: number, kind: UnitKind, target = 4): NiceScale {
    let lo = low
    let hi = high
    if (!(hi > lo)) hi = lo + (Math.abs(lo) > 0 ? Math.abs(lo) * 0.1 : 1)
    const bytes = kind === 'bytes' || kind === 'bytes_ps'
    let unit = 1
    if (bytes) {
        const top = Math.max(Math.abs(hi), Math.abs(lo), 1)
        unit = Math.pow(1024, Math.min(4, Math.max(0, Math.floor(Math.log(top) / Math.log(1024)))))
    }
    const step = niceStep((hi - lo) / unit / target) * unit
    lo = Math.floor(lo / step) * step
    hi = Math.ceil(hi / step) * step
    const ticks: number[] = []
    for (let t = lo; t <= hi + step / 2; t += step) ticks.push(Math.abs(t) < step / 1e6 ? 0 : t)
    return { min: lo, max: hi, ticks }
}

export function tickLabel(value: number, kind: UnitKind): string {
    switch (kind) {
        case 'percent':
            return fnum(value)
        case 'bytes':
            return formatBytes(value)
        case 'bytes_ps':
            return formatBytes(value)
        default:
            return fnum(value, Math.abs(value) < 10 ? 2 : Math.abs(value) < 100 ? 1 : 0)
    }
}

/** The tooltip formatter of each unit kind. */
export function valueFormatter(kind: UnitKind): (value: number) => string {
    switch (kind) {
        case 'percent':
            return (v) => formatPercent(v, 1)
        case 'bytes':
            return formatBytes
        case 'bytes_ps':
            return formatBytesPerSec
        default:
            return (v) => fnum(v, smartDigits(v))
    }
}

/** Calendar steps for the time axis, in ms. */
const TIME_STEPS = [
    60e3, 5 * 60e3, 10 * 60e3, 15 * 60e3, 30 * 60e3, 3600e3, 2 * 3600e3, 3 * 3600e3, 6 * 3600e3, 12 * 3600e3, 86400e3,
    2 * 86400e3, 7 * 86400e3, 14 * 86400e3,
]

/** Time-axis ticks at round Tehran-local times, about `target` of them. */
export function timeTicks(from: number, to: number, target = 6): { ticks: number[]; step: number } {
    const span = Math.max(1, to - from)
    const step = TIME_STEPS.find((s) => span / s <= target) ?? 30 * 86400e3
    const ticks: number[] = []
    let t = Math.ceil((from + TEHRAN_OFFSET_MS) / step) * step - TEHRAN_OFFSET_MS
    for (; t <= to; t += step) ticks.push(t)
    return { ticks, step }
}

export function timeTickLabel(ms: number, step: number): string {
    return step >= 86400e3 ? jalaliShort(ms) : clockTime(ms)
}

// --- Small numeric helpers used by stats ------------------------------------

export function percentile(values: number[], p: number): number | null {
    if (values.length === 0) return null
    const sorted = [...values].sort((a, b) => a - b)
    const index = Math.min(sorted.length - 1, Math.max(0, Math.ceil((p / 100) * sorted.length) - 1))
    return sorted[index]
}

export function mean(values: number[]): number | null {
    return values.length === 0 ? null : values.reduce((sum, v) => sum + v, 0) / values.length
}
