import type { RenewalStatus } from './api'

export const renewalStatusLabel: Record<RenewalStatus, string> = {
    scheduled: 'برنامه‌ریزی‌شده',
    recorded: 'ثبت‌شده',
    pending: 'در انتظار نرخ ارز',
    disabled: 'غیرفعال',
}

export function quoteTime(value: string | null | undefined): string {
    if (!value) return '—'
    const date = new Date(value)
    if (!Number.isFinite(date.getTime())) return value
    return new Intl.DateTimeFormat('fa-IR', {
        timeZone: 'Asia/Tehran', calendar: 'gregory', year: 'numeric', month: '2-digit',
        day: '2-digit', hour: '2-digit', minute: '2-digit',
    }).format(date)
}
