import { Eye, KeyRound, Lock, MoreHorizontal, Plus, Power, Unlock } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuItem,
    DropdownMenuSeparator,
    DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { cn } from '@/lib/utils'
import type { ResellerMember } from '@/types'
import { fa } from '../profit/format'
import { Num } from '../profit/parts'
import { faAgo, gbOf } from './format'
import { Chip } from './parts'

export interface MemberActions {
    busyId: number | null
    onGrant: (m: ResellerMember) => void
    onUsers: (m: ResellerMember) => void
    onPassword: (m: ResellerMember) => void
    onToggleLock: (m: ResellerMember) => void
    onToggleActive: (m: ResellerMember) => void
}

/** Active / disabled / locked, as pills; a member can be disabled and locked at once. */
export function MemberStatus({ member }: { member: ResellerMember }) {
    const billingLock = member.locked && member.lock_reason !== 'reseller'
    return (
        <div className="flex flex-wrap items-center gap-1.5">
            {member.is_active && !member.locked && <Chip tone="ok">فعال</Chip>}
            {!member.is_active && <Chip tone="bad">غیرفعال</Chip>}
            {member.locked && (
                <Chip tone="warn" title={billingLock ? 'قفل مالی؛ فقط مدیر سیستم می‌تواند بازش کند' : 'شما قفلش کرده‌اید'}>
                    {billingLock ? 'قفل مالی' : 'قفل‌شده'}
                </Chip>
            )}
        </div>
    )
}

function Usage({ member, compact }: { member: ResellerMember; compact?: boolean }) {
    const total = member.initial_traffic
    const spent = total > 0 ? Math.min(100, Math.max(0, (member.used_traffic / total) * 100)) : 0
    const empty = member.traffic <= 0
    return (
        <div className={cn('min-w-[9.5rem] space-y-1.5', compact && 'min-w-0')}>
            <div className="flex items-baseline justify-between gap-2 text-sm">
                <span className={cn('font-bold', empty && 'text-destructive')}>
                    <Num>{gbOf(member.traffic)}</Num> <span className="font-normal text-muted-foreground">گیگ مانده</span>
                </span>
                <span className="pf-caption text-muted-foreground">
                    از <Num>{gbOf(total)}</Num>
                </span>
            </div>
            <div
                className="h-1.5 overflow-hidden rounded-full bg-muted"
                role="progressbar"
                aria-label="حجم مصرف‌شده"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={Math.round(spent)}
            >
                <div className={cn('h-full rounded-full', empty ? 'bg-destructive' : 'bg-primary')} style={{ width: `${spent}%` }} />
            </div>
        </div>
    )
}

function RowMenu({ member, actions }: { member: ResellerMember; actions: MemberActions }) {
    const busy = actions.busyId === member.admin_id
    // A lock the billing side set is not the reseller's to lift.
    const lockedByBilling = member.locked && member.lock_reason !== 'reseller'
    return (
        <DropdownMenu dir="rtl">
            <DropdownMenuTrigger asChild>
                <Button
                    variant="ghost"
                    size="icon"
                    className="h-9 w-9"
                    aria-label={`عملیات ${member.username}`}
                    disabled={busy}
                >
                    <MoreHorizontal className="h-4 w-4" />
                </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start" className="w-52">
                <DropdownMenuItem className="gap-2" onSelect={() => actions.onUsers(member)}>
                    <Eye className="h-4 w-4" />
                    مشاهده کاربران
                </DropdownMenuItem>
                <DropdownMenuItem className="gap-2" onSelect={() => actions.onPassword(member)}>
                    <KeyRound className="h-4 w-4" />
                    تغییر رمز
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem
                    className="gap-2"
                    disabled={lockedByBilling}
                    onSelect={() => actions.onToggleLock(member)}
                >
                    {member.locked ? <Unlock className="h-4 w-4" /> : <Lock className="h-4 w-4" />}
                    {member.locked ? (lockedByBilling ? 'باز کردن قفل (مالی)' : 'باز کردن قفل') : 'قفل کردن'}
                </DropdownMenuItem>
                <DropdownMenuItem
                    className={cn('gap-2', member.is_active && 'text-destructive focus:text-destructive')}
                    onSelect={() => actions.onToggleActive(member)}
                >
                    <Power className="h-4 w-4" />
                    {member.is_active ? 'غیرفعال کردن' : 'فعال کردن'}
                </DropdownMenuItem>
            </DropdownMenuContent>
        </DropdownMenu>
    )
}

function GrantButton({ member, actions }: { member: ResellerMember; actions: MemberActions }) {
    return (
        <Button variant="outline" size="sm" className="gap-1.5" onClick={() => actions.onGrant(member)}>
            <Plus className="h-4 w-4" />
            افزایش حجم
        </Button>
    )
}

const TH = 'h-11 px-3 text-start text-xs font-bold'
const TD = 'px-3 py-3'

export function MemberTable({ members, actions }: { members: ResellerMember[]; actions: MemberActions }) {
    return (
        <div className="hidden md:block">
            <Table>
                <TableHeader>
                    <TableRow className="hover:bg-transparent">
                        <TableHead className={TH}>ادمین</TableHead>
                        <TableHead className={TH}>پنل</TableHead>
                        <TableHead className={TH}>حجم</TableHead>
                        <TableHead className={TH}>کاربران</TableHead>
                        <TableHead className={TH}>آخرین فعالیت</TableHead>
                        <TableHead className={TH}>وضعیت</TableHead>
                        <TableHead className={cn(TH, 'w-px')}>
                            <span className="sr-only">عملیات</span>
                        </TableHead>
                    </TableRow>
                </TableHeader>
                <TableBody>
                    {members.map((m) => (
                        <TableRow key={m.admin_id} className={cn(!m.is_active && 'opacity-80')}>
                            <TableCell className={TD}>
                                <span dir="ltr" className="font-mono text-sm font-semibold">
                                    {m.username}
                                </span>
                            </TableCell>
                            <TableCell className={cn(TD, 'text-sm text-muted-foreground')}>{m.panel}</TableCell>
                            <TableCell className={TD}>
                                <Usage member={m} />
                            </TableCell>
                            <TableCell className={cn(TD, 'text-sm')}>
                                <Num>{fa(m.users_count)}</Num>
                            </TableCell>
                            <TableCell className={cn(TD, 'whitespace-nowrap text-sm text-muted-foreground')}>
                                {faAgo(m.last_activity)}
                            </TableCell>
                            <TableCell className={TD}>
                                <MemberStatus member={m} />
                            </TableCell>
                            <TableCell className={TD}>
                                <div className="flex items-center justify-end gap-1">
                                    <GrantButton member={m} actions={actions} />
                                    <RowMenu member={m} actions={actions} />
                                </div>
                            </TableCell>
                        </TableRow>
                    ))}
                </TableBody>
            </Table>
        </div>
    )
}

/** Phones get one card per member instead of a table. */
export function MemberCards({ members, actions }: { members: ResellerMember[]; actions: MemberActions }) {
    return (
        <div className="space-y-3 md:hidden">
            {members.map((m) => (
                <div key={m.admin_id} className={cn('space-y-3 rounded-xl border p-3.5', !m.is_active && 'opacity-80')}>
                    <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0 space-y-1.5">
                            <div dir="ltr" className="truncate text-start font-mono text-sm font-semibold">
                                {m.username}
                            </div>
                            <MemberStatus member={m} />
                        </div>
                        <RowMenu member={m} actions={actions} />
                    </div>
                    <Usage member={m} compact />
                    <dl className="grid grid-cols-3 gap-2 text-sm">
                        <div className="min-w-0">
                            <dt className="pf-caption text-muted-foreground">پنل</dt>
                            <dd className="truncate">{m.panel}</dd>
                        </div>
                        <div>
                            <dt className="pf-caption text-muted-foreground">کاربران</dt>
                            <dd>
                                <Num>{fa(m.users_count)}</Num>
                            </dd>
                        </div>
                        <div className="min-w-0">
                            <dt className="pf-caption text-muted-foreground">فعالیت</dt>
                            <dd className="truncate">{faAgo(m.last_activity)}</dd>
                        </div>
                    </dl>
                    <div className="flex gap-2">
                        <Button variant="outline" size="sm" className="flex-1 gap-1.5" onClick={() => actions.onGrant(m)}>
                            <Plus className="h-4 w-4" />
                            افزایش حجم
                        </Button>
                        <Button variant="outline" size="sm" className="flex-1 gap-1.5" onClick={() => actions.onUsers(m)}>
                            <Eye className="h-4 w-4" />
                            کاربران
                        </Button>
                    </div>
                </div>
            ))}
        </div>
    )
}
