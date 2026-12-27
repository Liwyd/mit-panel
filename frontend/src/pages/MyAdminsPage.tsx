import { useCallback, useEffect, useMemo, useState } from 'react'
import { Plus, Search } from 'lucide-react'
import { toast } from 'sonner'
import { resellerAPI } from '@/lib/api'
import { PageLayout } from '@/components/PageLayout'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Card } from '@/components/ui/card'
import type { ResellerMe, ResellerMember } from '@/types'
import { fa } from './profit/format'
import { Num, Quiet, SectionCard, SkeletonCard } from './profit/parts'
import { gbOf } from './reseller/format'
import { ConfirmDialog, failure } from './reseller/parts'
import { BotRequestsSection } from './reseller/BotRequestsSection'
import { CreateMemberDialog, GrantDialog, MemberUsersDialog, PasswordDialog, PromoteDialog } from './reseller/MemberDialogs'
import { MemberCards, MemberTable, type MemberActions } from './reseller/MemberList'
import { isDirect, matchesMember, memberRows } from './reseller/tree'

type Pending = { kind: 'lock' | 'disable' | 'demote'; member: ResellerMember }

function Tile({ label, children, hint }: { label: string; children: React.ReactNode; hint?: string }) {
    return (
        <Card className="min-w-0 p-4 sm:p-5">
            <div className="pf-caption text-muted-foreground">{label}</div>
            <div className="mt-1 text-2xl font-black leading-tight">{children}</div>
            {hint && <div className="pf-caption mt-1 text-muted-foreground">{hint}</div>}
        </Card>
    )
}

export function MyAdminsPage() {
    const [me, setMe] = useState<ResellerMe | null>(null)
    const [members, setMembers] = useState<ResellerMember[] | null>(null)
    const [failed, setFailed] = useState<string | null>(null)
    const [query, setQuery] = useState('')
    const [creating, setCreating] = useState(false)
    const [granting, setGranting] = useState<ResellerMember | null>(null)
    const [resetting, setResetting] = useState<ResellerMember | null>(null)
    const [viewing, setViewing] = useState<ResellerMember | null>(null)
    const [pending, setPending] = useState<Pending | null>(null)
    const [busyId, setBusyId] = useState<number | null>(null)
    const [promoting, setPromoting] = useState<ResellerMember | null>(null)
    const [collapsed, setCollapsed] = useState<ReadonlySet<number>>(() => new Set())

    // The profile (panels, link, totals) and the member list arrive together.
    const load = useCallback(async () => {
        try {
            const [profile, list] = await Promise.all([resellerAPI.me(), resellerAPI.members()])
            setMe(profile)
            setMembers(list)
            setFailed(null)
        } catch (err) {
            setFailed(failure(err, 'بارگذاری ادمین‌ها انجام نشد'))
        }
    }, [])

    useEffect(() => {
        load()
    }, [load])

    const runAction = useCallback(
        async (member: ResellerMember, action: 'lock' | 'unlock' | 'enable' | 'disable', done: string) => {
            setBusyId(member.admin_id)
            try {
                await resellerAPI.memberAction(member.admin_id, action)
                toast.success(done)
                await load()
            } catch (err) {
                toast.error(failure(err, 'عملیات انجام نشد'))
            } finally {
                setBusyId(null)
                setPending(null)
            }
        },
        [load]
    )

    const demote = useCallback(
        async (member: ResellerMember) => {
            setBusyId(member.admin_id)
            try {
                await resellerAPI.demoteMember(member.admin_id)
                toast.success(`نمایندگی ${member.username} لغو شد`)
                await load()
            } catch (err) {
                toast.error(failure(err, 'لغو نمایندگی انجام نشد'))
            } finally {
                setBusyId(null)
                setPending(null)
            }
        },
        [load]
    )

    const canAppoint = me?.can_appoint === true
    // null for everyone but a prepaid reseller (and against an older server).
    const balance = me?.billing === 'prepaid' && typeof me.balance_bytes === 'number' ? me.balance_bytes : null

    const actions: MemberActions = {
        busyId,
        onGrant: setGranting,
        onUsers: setViewing,
        onPassword: setResetting,
        onToggleLock: (m) => (m.locked ? runAction(m, 'unlock', `قفل ${m.username} باز شد`) : setPending({ kind: 'lock', member: m })),
        onToggleActive: (m) =>
            m.is_active ? setPending({ kind: 'disable', member: m }) : runAction(m, 'enable', `${m.username} فعال شد`),
        canAppoint,
        onPromote: setPromoting,
        onDemote: (m) => setPending({ kind: 'demote', member: m }),
        onToggleRow: (id) =>
            setCollapsed((prev) => {
                const next = new Set(prev)
                if (!next.delete(id)) next.add(id)
                return next
            }),
    }

    const q = query.trim().toLowerCase()
    const rows = useMemo(() => memberRows(members ?? [], collapsed, q), [members, collapsed, q])
    const found = q ? (members ?? []).filter((m) => matchesMember(m, q)).length : 0

    const stats = me?.stats

    return (
        <PageLayout>
            <div dir="rtl" lang="fa" className="profit-page mx-auto w-full max-w-[1400px] space-y-5 p-4 md:space-y-6 md:p-6">
                <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
                    <div>
                        <h1 className="text-2xl font-black tracking-normal md:text-3xl">مدیریت ادمین‌هایم</h1>
                        <p className="pf-body text-muted-foreground">
                            ادمین‌هایی که زیر نظر شما هستند: حجم بدهید، قفل کنید و کاربرانشان را ببینید.
                        </p>
                    </div>
                    <Button className="gap-2 self-start sm:self-auto" onClick={() => setCreating(true)} disabled={!me}>
                        <Plus className="h-4 w-4" />
                        ساخت ادمین جدید
                    </Button>
                </div>

                {failed && members === null ? (
                    <SectionCard title="ادمین‌ها">
                        <Quiet>{failed}</Quiet>
                        <div className="flex justify-center">
                            <Button variant="outline" onClick={load}>
                                تلاش دوباره
                            </Button>
                        </div>
                    </SectionCard>
                ) : (
                    <>
                        {stats ? (
                            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
                                <Tile label="ادمین‌ها" hint={`${fa(stats.active_members)} فعال`}>
                                    <Num>{fa(stats.members)}</Num>
                                </Tile>
                                <Tile label="قفل یا غیرفعال" hint={`${fa(stats.locked_members)} قفل · ${fa(stats.disabled_members)} غیرفعال`}>
                                    <Num>{fa(stats.locked_members + stats.disabled_members)}</Num>
                                </Tile>
                                <Tile label="حجم باقی‌مانده‌ی ادمین‌ها">
                                    <Num>{gbOf(stats.members_remaining_bytes)}</Num>{' '}
                                    <span className="text-sm font-normal text-muted-foreground">گیگ</span>
                                </Tile>
                                {balance !== null ? (
                                    <Tile
                                        label="حجم قابل واگذاری"
                                        hint={
                                            // Handed out under the old rule: still invoiced once.
                                            stats.uninvoiced_grant_bytes > 0
                                                ? `${gbOf(stats.uninvoiced_grant_bytes)} گیگِ قبلی در فاکتور هفتگی بعدی می‌آید`
                                                : 'آنچه می‌دهید از همین کم می‌شود'
                                        }
                                    >
                                        <Num>{gbOf(balance)}</Num>{' '}
                                        <span className="text-sm font-normal text-muted-foreground">گیگ</span>
                                    </Tile>
                                ) : me?.billing === 'metered' && !stats.uninvoiced_grant_bytes ? (
                                    <Tile label="صورتحساب" hint="هزینه بر اساس مصرف واقعی همه‌ی زیرمجموعه حساب می‌شود">
                                        مصرفی
                                    </Tile>
                                ) : (
                                    <Tile label="در انتظار صورتحساب هفتگی" hint="حجمی که داده‌اید و هنوز فاکتور نشده">
                                        <Num>{gbOf(stats.uninvoiced_grant_bytes)}</Num>{' '}
                                        <span className="text-sm font-normal text-muted-foreground">گیگ</span>
                                    </Tile>
                                )}
                            </div>
                        ) : (
                            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
                                {[0, 1, 2, 3].map((i) => (
                                    <SkeletonCard key={i} height="6.5rem" compact />
                                ))}
                            </div>
                        )}

                        <BotRequestsSection nested={me?.has_bot_features === false} />

                        <SectionCard
                            title="ادمین‌ها"
                            subtitle={
                                members === null
                                    ? undefined
                                    : query
                                      ? `${fa(found)} از ${fa(members.length)} ادمین`
                                      : `${fa(members.length)} ادمین`
                            }
                            action={
                                <div className="relative w-full sm:w-72">
                                    <Search className="pointer-events-none absolute start-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                                    <Input
                                        dir="rtl"
                                        className="ps-10"
                                        placeholder="جستجوی نام کاربری یا پنل…"
                                        value={query}
                                        onChange={(e) => setQuery(e.target.value)}
                                        aria-label="جستجوی ادمین"
                                    />
                                </div>
                            }
                        >
                            {members === null ? (
                                <SkeletonCard height="14rem" />
                            ) : members.length === 0 ? (
                                <div className="space-y-3 py-8 text-center">
                                    <p className="pf-body text-muted-foreground">هنوز ادمینی نساخته‌اید.</p>
                                    <Button onClick={() => setCreating(true)} className="gap-2">
                                        <Plus className="h-4 w-4" />
                                        ساخت اولین ادمین
                                    </Button>
                                </div>
                            ) : rows.length === 0 ? (
                                <Quiet>ادمینی با این مشخصات پیدا نشد.</Quiet>
                            ) : (
                                <>
                                    <MemberCards rows={rows} actions={actions} />
                                    <MemberTable rows={rows} actions={actions} />
                                </>
                            )}
                        </SectionCard>
                    </>
                )}
            </div>

            <CreateMemberDialog
                open={creating}
                onOpenChange={setCreating}
                panels={me?.panels ?? []}
                slug={me?.reseller.slug ?? ''}
                balance={balance}
                billing={me?.billing}
                onCreated={load}
            />
            <GrantDialog
                member={granting}
                balance={balance}
                billing={me?.billing}
                onClose={() => setGranting(null)}
                onDone={load}
            />
            <PasswordDialog
                member={resetting}
                // A deeper admin cannot sign in through this reseller's link.
                slug={resetting && !isDirect(resetting) ? '' : (me?.reseller.slug ?? '')}
                onClose={() => setResetting(null)}
            />
            <PromoteDialog member={promoting} panels={me?.panels ?? []} onClose={() => setPromoting(null)} onDone={load} />
            <MemberUsersDialog member={viewing} onClose={() => setViewing(null)} />
            <ConfirmDialog
                open={pending !== null}
                destructive
                busy={pending !== null && busyId === pending.member.admin_id}
                title={
                    pending?.kind === 'demote'
                        ? 'لغو نمایندگی'
                        : pending?.kind === 'lock'
                          ? 'قفل کردن ادمین'
                          : 'غیرفعال کردن ادمین'
                }
                description={
                    pending?.kind === 'demote' ? (
                        <>
                            نمایندگی <bdi dir="ltr" className="font-mono">{pending.member.username}</bdi> لغو می‌شود و ادمین‌های زیرمجموعه‌اش به شما منتقل می‌شوند؛ از آن پس باید از لینک پنل شما وارد شوند. خودش همچنان ادمین شما می‌ماند.
                        </>
                    ) : pending?.kind === 'lock' ? (
                        <>
                            <bdi dir="ltr" className="font-mono">{pending.member.username}</bdi> دیگر نمی‌تواند وارد پنل شود تا قفلش را باز کنید. کاربرانش دست‌نخورده می‌مانند.
                        </>
                    ) : (
                        <>
                            <bdi dir="ltr" className="font-mono">{pending?.member.username}</bdi> غیرفعال می‌شود و تا فعال‌سازی دوباره نمی‌تواند وارد پنل شود.
                        </>
                    )
                }
                confirm={pending?.kind === 'demote' ? 'لغو نمایندگی' : pending?.kind === 'lock' ? 'قفل کن' : 'غیرفعال کن'}
                onCancel={() => setPending(null)}
                onConfirm={() => {
                    if (!pending) return
                    if (pending.kind === 'demote') demote(pending.member)
                    else if (pending.kind === 'lock') runAction(pending.member, 'lock', `${pending.member.username} قفل شد`)
                    else runAction(pending.member, 'disable', `${pending.member.username} غیرفعال شد`)
                }}
            />
        </PageLayout>
    )
}
