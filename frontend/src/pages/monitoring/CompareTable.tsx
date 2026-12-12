import { useMemo, useState, type ReactNode } from 'react'
import { ArrowDown, ArrowUp, ChevronDown, ChevronsUpDown, ChevronUp } from 'lucide-react'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { cn } from '@/lib/utils'
import type { MonFleetServer } from '@/types'
import { Num } from '../profit/parts'
import { certTone, daysText } from './certs'
import { DASH, fnum, formatBitsPerSec, formatBytes, formatDecimal, formatPercent, toMs } from './format'
import { MAX_SERIES, SEVERITY_RANK } from './meta'
import { Check, Chip, percentTone, Rel, SeverityBadge, StatusDot } from './parts'

type Sortable = number | string | null

interface Col {
    key: string
    label: string
    hint?: string
    /** Which end is the worrying one: a first click on the header lists it first. */
    worst: 'high' | 'low'
    sort: (s: MonFleetServer) => Sortable
    cell: (s: MonFleetServer) => ReactNode
    /** Shown only when some server reports it. */
    optional?: boolean
}

const STATUS_RANK = { online: 0, stale: 1, connecting: 2, offline: 3 } as const

function num(value: number | null | undefined, render: (v: number) => ReactNode): ReactNode {
    return value === null || value === undefined ? <span className="text-muted-foreground">{DASH}</span> : <Num>{render(value)}</Num>
}

const COLUMNS: Col[] = [
    {
        key: 'status',
        label: 'وضعیت',
        worst: 'high',
        sort: (s) => STATUS_RANK[s.status],
        cell: (s) => <StatusDot status={s.status} />,
    },
    {
        key: 'cpu',
        label: 'CPU',
        worst: 'high',
        sort: (s) => s.latest?.cpu ?? null,
        cell: (s) => (
            <span className={percentTone(s.latest?.cpu ?? null, 80, 90)}>{num(s.latest?.cpu, (v) => formatPercent(v))}</span>
        ),
    },
    {
        key: 'psi',
        label: 'فشار CPU',
        hint: 'PSI: درصد زمانی که پردازه‌ها برای CPU منتظر مانده‌اند',
        worst: 'high',
        sort: (s) => s.latest?.psi_cpu10 ?? null,
        cell: (s) => (
            <span className={percentTone(s.latest?.psi_cpu10 ?? null, 25, 50)}>
                {num(s.latest?.psi_cpu10, (v) => formatPercent(v))}
            </span>
        ),
    },
    {
        key: 'ram',
        label: 'RAM آزاد',
        hint: 'حافظه‌ی در دسترس (available)، نه فقط free',
        worst: 'low',
        sort: (s) => s.latest?.mem_avail ?? null,
        cell: (s) => num(s.latest?.mem_avail, formatBytes),
    },
    {
        key: 'swap',
        label: 'Swap',
        hint: 'حجم مصرفی؛ اگر عامل نرخ جابه‌جایی را بدهد، همان مبنای مرتب‌سازی است',
        worst: 'high',
        sort: (s) => s.latest?.swap_io_ps ?? s.latest?.swap_used ?? null,
        cell: (s) => (
            <span className="flex flex-col items-end leading-tight">
                {num(s.latest?.swap_used, formatBytes)}
                {s.latest?.swap_io_ps != null && (
                    <Num className="pf-caption text-muted-foreground">{formatDecimal(s.latest.swap_io_ps, 0)} صفحه/ثانیه</Num>
                )}
            </span>
        ),
    },
    {
        key: 'disk',
        label: 'دیسک',
        worst: 'high',
        sort: (s) => s.latest?.disk_pct ?? null,
        cell: (s) => (
            <span className={percentTone(s.latest?.disk_pct ?? null, 80, 90)}>{num(s.latest?.disk_pct, (v) => formatPercent(v))}</span>
        ),
    },
    {
        key: 'net',
        label: 'پهنای باند',
        hint: 'دریافت و ارسال لحظه‌ای (بیت بر ثانیه)',
        worst: 'high',
        sort: (s) => (s.latest && s.latest.net_rx_bps !== null && s.latest.net_tx_bps !== null ? s.latest.net_rx_bps + s.latest.net_tx_bps : null),
        cell: (s) =>
            s.latest && (s.latest.net_rx_bps !== null || s.latest.net_tx_bps !== null) ? (
                <span className="flex flex-col items-end gap-0.5 leading-tight">
                    <Num className="flex items-center gap-1">
                        <ArrowDown className="h-3 w-3 text-[color:var(--pf-s1)]" />
                        {formatBitsPerSec(s.latest.net_rx_bps)}
                    </Num>
                    <Num className="flex items-center gap-1">
                        <ArrowUp className="h-3 w-3 text-[color:var(--pf-s2)]" />
                        {formatBitsPerSec(s.latest.net_tx_bps)}
                    </Num>
                </span>
            ) : (
                <span className="text-muted-foreground">{DASH}</span>
            ),
    },
    {
        key: 'retrans',
        label: 'Retrans',
        hint: 'درصد بسته‌های TCP که دوباره ارسال شده‌اند',
        worst: 'high',
        optional: true,
        sort: (s) => s.latest?.tcp_retrans_pct ?? null,
        cell: (s) => (
            <span className={percentTone(s.latest?.tcp_retrans_pct ?? null, 2, 5)}>
                {num(s.latest?.tcp_retrans_pct, (v) => formatPercent(v, 1))}
            </span>
        ),
    },
    {
        key: 'services',
        label: 'سلامت سرویس‌ها',
        worst: 'high',
        sort: (s) => s.services_bad,
        cell: (s) =>
            s.services_bad > 0 ? (
                <Chip tone="bad">
                    <Num>{fnum(s.services_bad)}</Num> ناسالم
                </Chip>
            ) : (
                <span className="text-muted-foreground">سالم</span>
            ),
    },
    {
        key: 'alerts',
        label: 'هشدارها',
        worst: 'high',
        sort: (s) => (s.severity ? SEVERITY_RANK[s.severity] * 1000 : 0) + s.alerts.length,
        cell: (s) =>
            s.alerts.length > 0 ? (
                <span className="flex items-center justify-end gap-1.5">
                    {s.severity && <SeverityBadge severity={s.severity} />}
                    <Num>{fnum(s.alerts.length)}</Num>
                </span>
            ) : (
                <span className="text-muted-foreground">{DASH}</span>
            ),
    },
    {
        key: 'certs',
        label: 'گواهی',
        hint: 'نزدیک‌ترین انقضا',
        worst: 'low',
        sort: (s) => s.certs_min_days,
        cell: (s) =>
            s.certs_min_days === null ? (
                <span className="text-muted-foreground">{DASH}</span>
            ) : (
                <Chip tone={certTone(s.certs_min_days)}>{daysText(s.certs_min_days)}</Chip>
            ),
    },
    {
        key: 'seen',
        label: 'آخرین ارتباط',
        worst: 'low',
        sort: (s) => toMs(s.last_seen_at),
        cell: (s) => (s.last_seen_at ? <Rel ts={s.last_seen_at} /> : <span className="text-muted-foreground">{DASH}</span>),
    },
]

export function CompareTable({
    servers,
    selected,
    onSelect,
    onOpen,
}: {
    servers: MonFleetServer[]
    selected: number[]
    onSelect: (ids: number[]) => void
    onOpen: (id: number) => void
}) {
    const [sort, setSort] = useState<{ key: string; dir: 'asc' | 'desc' } | null>(null)

    const columns = useMemo(
        () => COLUMNS.filter((c) => !c.optional || servers.some((s) => c.sort(s) !== null)),
        [servers]
    )

    const rows = useMemo(() => {
        if (!sort) return servers
        const col = COLUMNS.find((c) => c.key === sort.key)
        if (!col) return servers
        const sign = sort.dir === 'asc' ? 1 : -1
        return [...servers].sort((a, b) => {
            const left = col.sort(a)
            const right = col.sort(b)
            // A missing value is last in either direction.
            if (left === null && right === null) return 0
            if (left === null) return 1
            if (right === null) return -1
            return (typeof left === 'string' ? left.localeCompare(String(right)) : left - (right as number)) * sign
        })
    }, [servers, sort])

    const toggle = (col: Col) => {
        const first = col.worst === 'high' ? 'desc' : 'asc'
        setSort((current) =>
            current?.key === col.key ? { key: col.key, dir: current.dir === 'asc' ? 'desc' : 'asc' } : { key: col.key, dir: first }
        )
    }

    const flip = (id: number, on: boolean) => onSelect(on ? [...selected, id] : selected.filter((x) => x !== id))
    const full = selected.length >= MAX_SERIES

    return (
        <Table>
            <TableHeader>
                <TableRow className="hover:bg-transparent">
                    <TableHead className="w-10 px-3" />
                    <TableHead className="pf-body whitespace-nowrap px-3 text-start font-bold">
                        <button type="button" onClick={() => setSort(null)} className="font-bold" title="ترتیب اصلی سرورها">
                            سرور
                        </button>
                    </TableHead>
                    {columns.map((col) => {
                        const active = sort?.key === col.key
                        const Icon = !active ? ChevronsUpDown : sort?.dir === 'asc' ? ChevronUp : ChevronDown
                        return (
                            <TableHead
                                key={col.key}
                                aria-sort={active ? (sort?.dir === 'asc' ? 'ascending' : 'descending') : 'none'}
                                className="pf-body whitespace-nowrap px-3 text-end font-bold"
                            >
                                <button
                                    type="button"
                                    onClick={() => toggle(col)}
                                    title={col.hint}
                                    className={cn(
                                        'inline-flex items-center gap-1 font-bold hover:text-foreground',
                                        active ? 'text-foreground' : 'text-muted-foreground'
                                    )}
                                >
                                    {col.label}
                                    <Icon className="h-3.5 w-3.5" />
                                </button>
                            </TableHead>
                        )
                    })}
                </TableRow>
            </TableHeader>
            <TableBody>
                {rows.map((server) => {
                    const isSelected = selected.includes(server.id)
                    const dim = server.status !== 'online'
                    return (
                        <TableRow key={server.id} data-state={isSelected ? 'selected' : undefined}>
                            <TableCell className="px-3">
                                <Check
                                    checked={isSelected}
                                    disabled={!isSelected && full}
                                    onChange={(on) => flip(server.id, on)}
                                    label={`مقایسه‌ی ${server.name}`}
                                    title={!isSelected && full ? `حداکثر ${fnum(MAX_SERIES)} سرور` : undefined}
                                />
                            </TableCell>
                            <TableCell className="pf-body whitespace-nowrap px-3 text-start font-bold">
                                <button type="button" onClick={() => onOpen(server.id)} className="flex items-center gap-2 hover:underline">
                                    <StatusDot status={server.status} />
                                    {server.name}
                                </button>
                            </TableCell>
                            {columns.map((col) => (
                                <TableCell
                                    key={col.key}
                                    className={cn('pf-body whitespace-nowrap px-3 text-end', dim && col.key !== 'status' && col.key !== 'seen' && 'opacity-60')}
                                >
                                    {col.cell(server)}
                                </TableCell>
                            ))}
                        </TableRow>
                    )
                })}
            </TableBody>
        </Table>
    )
}
