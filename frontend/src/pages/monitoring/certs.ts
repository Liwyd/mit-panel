import type { MonCert } from '@/types'
import { DASH, toMs } from './format'

/** Days until a certificate expires; negative once it has. Null when unknown. */
export function daysLeft(cert: MonCert, now: number): number | null {
    if (typeof cert.days_left === 'number') return cert.days_left
    const expires = toMs(cert.not_after)
    return expires === null ? null : Math.floor((expires - now) / 86400000)
}

export type CertTone = 'good' | 'warn' | 'bad' | 'neutral'

/** The thresholds of the cert_expiry alert: warning < 14 days, critical < 5 or expired. */
export function certTone(days: number | null): CertTone {
    if (days === null) return 'neutral'
    if (days < 5) return 'bad'
    if (days < 14) return 'warn'
    return 'good'
}

export function daysText(days: number | null): string {
    if (days === null) return '—'
    // The API sends fractional days; whole days are what a person reads.
    const whole = days < 0 ? Math.ceil(days) : Math.floor(days)
    const n = new Intl.NumberFormat('fa-IR').format(Math.abs(whole))
    if (days < 0) return whole === 0 ? 'منقضی شده است' : `${n} روز پیش منقضی شد`
    if (whole === 0) return 'امروز منقضی می‌شود'
    return `${n} روز`
}

export const SOURCE_LABELS: Record<string, string> = {
    'acme.sh': 'acme.sh',
    certbot: 'certbot',
    file: 'فایل',
}

/** Who ignored a certificate. The automatic entry after a remove-from-renewal is worded for people. */
export function ignoredByText(by: string | null | undefined): string {
    if (!by) return DASH
    return by.startsWith('auto:') ? 'خودکار (حذف از تمدید acme.sh)' : by
}

export function ignoredReasonText(reason: string | null | undefined): string {
    if (!reason) return DASH
    return reason === 'removed from auto-renewal' ? 'از تمدید خودکار حذف شد' : reason
}
