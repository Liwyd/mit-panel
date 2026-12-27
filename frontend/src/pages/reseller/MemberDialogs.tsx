import { useEffect, useMemo, useState } from 'react'
import { Dices, Loader2, Search } from 'lucide-react'
import { toast } from 'sonner'
import { resellerAPI } from '@/lib/api'
import { loginLinkFor } from '@/lib/brand'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { formatExpiryWithDays } from '@/lib/utils'
import { lastOnlineInfo } from '@/lib/users'
import type { ClientsOutput, ResellerBilling, ResellerMember } from '@/types'
import { fa, parseNumber } from '../profit/format'
import { Num } from '../profit/parts'
import { copyText, faDate, gbOf, generatePassword } from './format'
import { Chip, CopyRow, failure, PanelChoice, volumeFailure } from './parts'
import { isDirect } from './tree'

const HEADER = 'pe-8 text-start sm:text-start'
const USERNAME_RE = /^[A-Za-z0-9][A-Za-z0-9_.-]{2,49}$/

function strongPassword(value: string): boolean {
    return (
        value.length >= 8 &&
        value.length <= 100 &&
        /^[\x21-\x7e]+$/.test(value) &&
        /[A-Za-z]/.test(value) &&
        /[0-9]/.test(value)
    )
}

function Buttons({ children }: { children: React.ReactNode }) {
    return <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-start">{children}</div>
}

function FieldBox({ id, label, hint, children }: { id?: string; label: string; hint?: string; children: React.ReactNode }) {
    return (
        <div className="space-y-1.5">
            <Label htmlFor={id} className="pf-body font-bold">
                {label}
            </Label>
            {children}
            {hint && <p className="pf-caption text-muted-foreground">{hint}</p>}
        </div>
    )
}

/** What the reseller must hand to the member: shown once, with a copy button each. */
function Credentials({
    username,
    password,
    panel,
    slug,
    onDone,
}: {
    username: string
    password: string
    panel?: string
    slug?: string
    onDone: () => void
}) {
    const link = slug ? loginLinkFor(slug) : ''
    const all = [`نام کاربری: ${username}`, `رمز عبور: ${password}`, panel ? `پنل: ${panel}` : '', link ? `لینک ورود: ${link}` : '']
        .filter(Boolean)
        .join('\n')
    return (
        <>
            <div className="space-y-3">
                <CopyRow label="نام کاربری" value={username} />
                <CopyRow label="رمز عبور" value={password} />
                {link && <CopyRow label="لینک ورود" value={link} />}
            </div>
            <p className="pf-caption rounded-lg bg-amber-500/10 px-3 py-2 text-amber-700 dark:text-amber-400">
                این رمز فقط همین یک بار نشان داده می‌شود؛ همین حالا آن را برای ادمین بفرستید.
            </p>
            <Buttons>
                <Button
                    onClick={async () => {
                        if (await copyText(all)) toast.success('همه‌ی اطلاعات کپی شد')
                        else toast.error('کپی انجام نشد؛ متن را دستی انتخاب کنید')
                    }}
                >
                    کپی همه
                </Button>
                <Button variant="outline" onClick={onDone}>
                    بستن
                </Button>
            </Buttons>
        </>
    )
}

function PasswordField({ id, value, onChange }: { id: string; value: string; onChange: (v: string) => void }) {
    return (
        <div className="flex items-center gap-2">
            <Input
                id={id}
                dir="ltr"
                autoComplete="new-password"
                autoCapitalize="off"
                spellCheck={false}
                className="font-mono"
                value={value}
                onChange={(e) => onChange(e.target.value.replace(/\s/g, ''))}
                placeholder="حداقل ۸ نویسه، شامل حرف و عدد"
            />
            <Button
                type="button"
                variant="outline"
                size="icon"
                className="h-11 w-11 shrink-0"
                aria-label="تولید رمز"
                title="تولید رمز"
                onClick={() => onChange(generatePassword())}
            >
                <Dices className="h-4 w-4" />
            </Button>
        </div>
    )
}

/** What a prepaid reseller still has to hand out; nothing for the others. */
function Balance({ bytes }: { bytes: number | null }) {
    if (bytes === null) return null
    return (
        <p className="pf-body rounded-lg bg-muted px-3 py-2">
            حجم قابل واگذاری: <b><Num>{gbOf(bytes)}</Num> گیگ</b>
        </p>
    )
}

// ------------------------------------------------------------------ create

export function CreateMemberDialog({
    open,
    onOpenChange,
    panels,
    slug,
    balance,
    billing,
    onCreated,
}: {
    open: boolean
    onOpenChange: (open: boolean) => void
    panels: string[]
    slug: string
    balance: number | null
    billing?: ResellerBilling
    onCreated: () => void
}) {
    return (
        <Dialog open={open} onOpenChange={onOpenChange}>
            <DialogContent dir="rtl" lang="fa" className="profit-page max-w-md">
                {/* Remounted on every open so a closed form never keeps old input. */}
                {open && (
                    <CreateForm
                        panels={panels}
                        slug={slug}
                        balance={balance}
                        billing={billing}
                        onClose={() => onOpenChange(false)}
                        onCreated={onCreated}
                    />
                )}
            </DialogContent>
        </Dialog>
    )
}

function CreateForm({
    panels,
    slug,
    balance,
    billing,
    onClose,
    onCreated,
}: {
    panels: string[]
    slug: string
    balance: number | null
    billing?: ResellerBilling
    onClose: () => void
    onCreated: () => void
}) {
    const [username, setUsername] = useState('')
    const [password, setPassword] = useState(() => generatePassword())
    const [panel, setPanel] = useState(panels[0] ?? '')
    const [gb, setGb] = useState('')
    const [telegram, setTelegram] = useState('')
    const [saving, setSaving] = useState(false)
    const [created, setCreated] = useState<{ username: string; password: string; panel: string } | null>(null)

    const submit = async () => {
        const name = username.trim()
        const volume = gb.trim() === '' ? 0 : parseNumber(gb)
        const tid = telegram.trim() === '' ? null : parseNumber(telegram)
        if (!USERNAME_RE.test(name)) {
            toast.error('نام کاربری باید ۳ تا ۵۰ نویسه انگلیسی (حرف، عدد، _ . -) باشد و با حرف یا عدد شروع شود')
            return
        }
        if (!strongPassword(password)) {
            toast.error('رمز باید ۸ تا ۱۰۰ نویسه انگلیسی، بدون فاصله و شامل حداقل یک حرف و یک عدد باشد')
            return
        }
        if (!panel) {
            toast.error('پنل را انتخاب کنید')
            return
        }
        if (!Number.isFinite(volume) || volume < 0 || volume > 100000) {
            toast.error('حجم اولیه باید عددی بین ۰ و ۱۰۰٬۰۰۰ گیگ باشد')
            return
        }
        if (tid !== null && (!Number.isInteger(tid) || tid < 1)) {
            toast.error('شناسه تلگرام باید یک عدد صحیح مثبت باشد')
            return
        }
        try {
            setSaving(true)
            await resellerAPI.createMember({ username: name, password, panel, gb: volume, telegram_id: tid })
            toast.success('ادمین ساخته شد')
            setCreated({ username: name, password, panel })
            onCreated()
        } catch (err) {
            const { message, insufficient } = volumeFailure(err, 'ساخت ادمین انجام نشد')
            toast.error(message)
            // Show what is really left.
            if (insufficient) onCreated()
        } finally {
            setSaving(false)
        }
    }

    if (created) {
        return (
            <>
                <DialogHeader className={HEADER}>
                    <DialogTitle className="tracking-normal">ادمین ساخته شد</DialogTitle>
                    <DialogDescription className="pf-body">
                        اطلاعات ورود <bdi dir="ltr" className="font-mono">{created.username}</bdi> را برایش بفرستید.
                    </DialogDescription>
                </DialogHeader>
                <Credentials {...created} slug={slug} onDone={onClose} />
            </>
        )
    }

    return (
        <>
            <DialogHeader className={HEADER}>
                <DialogTitle className="tracking-normal">ساخت ادمین جدید</DialogTitle>
                <DialogDescription className="pf-body">
                    ادمین روی پنلی که به شما اختصاص داده‌اند ساخته می‌شود
                    {billing === 'prepaid'
                        ? ' و حجم اولیه‌اش از حجم قابل واگذاری شما کم می‌شود.'
                        : billing === 'metered'
                          ? '؛ هزینه‌ی شما بر اساس مصرف واقعی حساب می‌شود.'
                          : ' و حجم اولیه‌اش به حساب شما ثبت می‌شود.'}
                </DialogDescription>
            </DialogHeader>
            <div className="space-y-4">
                <Balance bytes={balance} />
                <FieldBox id="rs-new-username" label="نام کاربری">
                    <Input
                        id="rs-new-username"
                        dir="ltr"
                        autoComplete="off"
                        autoCapitalize="off"
                        spellCheck={false}
                        className="font-mono"
                        value={username}
                        onChange={(e) => setUsername(e.target.value.replace(/\s/g, ''))}
                    />
                </FieldBox>
                <FieldBox id="rs-new-password" label="رمز عبور">
                    <PasswordField id="rs-new-password" value={password} onChange={setPassword} />
                </FieldBox>
                <div className="grid gap-4 sm:grid-cols-2">
                    <FieldBox label="پنل">
                        <Select value={panel} onValueChange={setPanel} dir="rtl" disabled={panels.length <= 1}>
                            <SelectTrigger aria-label="پنل">
                                <SelectValue placeholder="انتخاب پنل" />
                            </SelectTrigger>
                            <SelectContent dir="rtl">
                                {panels.map((name) => (
                                    <SelectItem key={name} value={name}>
                                        {name}
                                    </SelectItem>
                                ))}
                            </SelectContent>
                        </Select>
                    </FieldBox>
                    <FieldBox id="rs-new-gb" label="حجم اولیه (گیگ)">
                        <Input
                            id="rs-new-gb"
                            dir="ltr"
                            inputMode="decimal"
                            autoComplete="off"
                            placeholder="0"
                            value={gb}
                            onChange={(e) => setGb(e.target.value)}
                        />
                    </FieldBox>
                </div>
                <FieldBox id="rs-new-tid" label="شناسه تلگرام (اختیاری)" hint="برای اعلان‌های ربات؛ می‌توانید خالی بگذارید.">
                    <Input
                        id="rs-new-tid"
                        dir="ltr"
                        inputMode="numeric"
                        autoComplete="off"
                        value={telegram}
                        onChange={(e) => setTelegram(e.target.value)}
                    />
                </FieldBox>
            </div>
            <Buttons>
                <Button onClick={submit} disabled={saving}>
                    {saving && <Loader2 className="me-2 h-4 w-4 animate-spin" />}
                    ساخت ادمین
                </Button>
                <Button variant="outline" onClick={onClose} disabled={saving}>
                    انصراف
                </Button>
            </Buttons>
        </>
    )
}

// ------------------------------------------------------------------ grant

export function GrantDialog({
    member,
    balance,
    billing,
    onClose,
    onDone,
}: {
    member: ResellerMember | null
    balance: number | null
    billing?: ResellerBilling
    onClose: () => void
    onDone: () => void
}) {
    return (
        <Dialog open={member !== null} onOpenChange={(open) => !open && onClose()}>
            <DialogContent dir="rtl" lang="fa" className="profit-page max-w-sm">
                {member && (
                    <GrantForm
                        key={member.admin_id}
                        member={member}
                        balance={balance}
                        billing={billing}
                        onClose={onClose}
                        onDone={onDone}
                    />
                )}
            </DialogContent>
        </Dialog>
    )
}

const QUICK_GB = [10, 50, 100, 500]

function GrantForm({
    member,
    balance,
    billing,
    onClose,
    onDone,
}: {
    member: ResellerMember
    balance: number | null
    billing?: ResellerBilling
    onClose: () => void
    onDone: () => void
}) {
    const [gb, setGb] = useState('')
    const [saving, setSaving] = useState(false)

    const submit = async () => {
        const volume = parseNumber(gb)
        if (!Number.isFinite(volume) || volume <= 0 || volume > 100000) {
            toast.error('حجم باید عددی بزرگ‌تر از صفر و حداکثر ۱۰۰٬۰۰۰ گیگ باشد')
            return
        }
        try {
            setSaving(true)
            await resellerAPI.grant(member.admin_id, volume)
            toast.success(`${fa(volume)} گیگ به ${member.username} اضافه شد`)
            onDone()
            onClose()
        } catch (err) {
            const { message, insufficient } = volumeFailure(err, 'افزودن حجم انجام نشد')
            toast.error(message)
            if (insufficient) onDone()
        } finally {
            setSaving(false)
        }
    }

    return (
        <>
            <DialogHeader className={HEADER}>
                <DialogTitle className="tracking-normal">افزایش حجم</DialogTitle>
                <DialogDescription className="pf-body">
                    برای <bdi dir="ltr" className="font-mono">{member.username}</bdi>؛ حجم باقی‌مانده‌اش اکنون{' '}
                    <Num>{gbOf(member.traffic)}</Num> گیگ است.
                </DialogDescription>
            </DialogHeader>
            <div className="space-y-3">
                <Balance bytes={balance} />
                <FieldBox id="rs-grant-gb" label="حجم (گیگ)">
                    <Input
                        id="rs-grant-gb"
                        dir="ltr"
                        inputMode="decimal"
                        autoComplete="off"
                        autoFocus
                        value={gb}
                        onChange={(e) => setGb(e.target.value)}
                        onKeyDown={(e) => e.key === 'Enter' && submit()}
                    />
                </FieldBox>
                <div className="flex flex-wrap gap-2">
                    {QUICK_GB.map((n) => (
                        <button
                            key={n}
                            type="button"
                            onClick={() => setGb(String(n))}
                            className="rounded-full border border-input px-3 py-1 text-xs font-bold transition-colors hover:bg-accent hover:text-accent-foreground"
                        >
                            <Num>{fa(n)}</Num> گیگ
                        </button>
                    ))}
                </div>
                <p className="pf-caption text-muted-foreground">
                    این حجم همین حالا اضافه می‌شود
                    {billing === 'prepaid'
                        ? ' و از حجم قابل واگذاری شما کم می‌شود.'
                        : billing === 'metered'
                          ? '؛ صورتحساب شما هفتگی و بر اساس مصرف واقعی است.'
                          : billing === 'billed_later'
                            ? ' و در صورتحساب هفتگی به حساب شما نوشته می‌شود.'
                            : '.'}
                </p>
            </div>
            <Buttons>
                <Button onClick={submit} disabled={saving}>
                    {saving && <Loader2 className="me-2 h-4 w-4 animate-spin" />}
                    افزودن حجم
                </Button>
                <Button variant="outline" onClick={onClose} disabled={saving}>
                    انصراف
                </Button>
            </Buttons>
        </>
    )
}

// ------------------------------------------------------------------ promote

export function PromoteDialog({
    member,
    panels,
    onClose,
    onDone,
}: {
    member: ResellerMember | null
    panels: string[]
    onClose: () => void
    onDone: () => void
}) {
    return (
        <Dialog open={member !== null} onOpenChange={(open) => !open && onClose()}>
            <DialogContent dir="rtl" lang="fa" className="profit-page max-h-[90vh] max-w-md overflow-y-auto">
                {member && <PromoteForm key={member.admin_id} member={member} panels={panels} onClose={onClose} onDone={onDone} />}
            </DialogContent>
        </Dialog>
    )
}

function PromoteForm({
    member,
    panels,
    onClose,
    onDone,
}: {
    member: ResellerMember
    panels: string[]
    onClose: () => void
    onDone: () => void
}) {
    const [chosen, setChosen] = useState<string[]>(() => (panels.includes(member.panel) ? [member.panel] : []))
    const [saving, setSaving] = useState(false)

    const submit = async () => {
        if (!chosen.length) {
            toast.error('دست‌کم یک پنل را انتخاب کنید')
            return
        }
        try {
            setSaving(true)
            await resellerAPI.promoteMember(member.admin_id, chosen)
            toast.success(`${member.username} نماینده شد`)
            onDone()
            onClose()
        } catch (err) {
            toast.error(failure(err, 'تبدیل به نماینده انجام نشد'))
        } finally {
            setSaving(false)
        }
    }

    return (
        <>
            <DialogHeader className={HEADER}>
                <DialogTitle className="tracking-normal">تبدیل به نماینده</DialogTitle>
                <DialogDescription className="pf-body">
                    <bdi dir="ltr" className="font-mono">{member.username}</bdi> نماینده می‌شود:
                </DialogDescription>
            </DialogHeader>
            <ul className="pf-body list-disc space-y-1 ps-5 text-muted-foreground">
                <li>می‌تواند ادمین بسازد و از حجم خودش به آن‌ها بدهد.</li>
                <li>برند، رنگ و لینک ورود خودش را خواهد داشت. ربات اختصاصی نمی‌گیرد.</li>
                <li>همچنان زیرمجموعه‌ی شماست؛ او و ادمین‌هایش را می‌بینید و کنترل می‌کنید.</li>
                <li>حجم، کاربران و تاریخ انقضایش تغییری نمی‌کند.</li>
            </ul>
            <PanelChoice panels={panels} value={chosen} onChange={setChosen} />
            <Buttons>
                <Button onClick={submit} disabled={saving || !chosen.length}>
                    {saving && <Loader2 className="me-2 h-4 w-4 animate-spin" />}
                    تبدیل به نماینده
                </Button>
                <Button variant="outline" onClick={onClose} disabled={saving}>
                    انصراف
                </Button>
            </Buttons>
        </>
    )
}

// ------------------------------------------------------------------ password

export function PasswordDialog({
    member,
    slug,
    onClose,
}: {
    member: ResellerMember | null
    slug: string
    onClose: () => void
}) {
    return (
        <Dialog open={member !== null} onOpenChange={(open) => !open && onClose()}>
            <DialogContent dir="rtl" lang="fa" className="profit-page max-w-md">
                {member && <PasswordForm key={member.admin_id} member={member} slug={slug} onClose={onClose} />}
            </DialogContent>
        </Dialog>
    )
}

function PasswordForm({ member, slug, onClose }: { member: ResellerMember; slug: string; onClose: () => void }) {
    const [password, setPassword] = useState(() => generatePassword())
    const [saving, setSaving] = useState(false)
    const [changed, setChanged] = useState<string | null>(null)
    // The server refuses while a lock holds the password hash.
    const blocked = member.locked

    const submit = async () => {
        if (!strongPassword(password)) {
            toast.error('رمز باید ۸ تا ۱۰۰ نویسه انگلیسی، بدون فاصله و شامل حداقل یک حرف و یک عدد باشد')
            return
        }
        try {
            setSaving(true)
            await resellerAPI.resetPassword(member.admin_id, password)
            toast.success('رمز عبور تغییر کرد')
            setChanged(password)
        } catch (err) {
            toast.error(failure(err, 'تغییر رمز انجام نشد'))
        } finally {
            setSaving(false)
        }
    }

    if (changed) {
        return (
            <>
                <DialogHeader className={HEADER}>
                    <DialogTitle className="tracking-normal">رمز جدید ثبت شد</DialogTitle>
                    <DialogDescription className="pf-body">
                        رمز <bdi dir="ltr" className="font-mono">{member.username}</bdi> تغییر کرد.
                    </DialogDescription>
                </DialogHeader>
                <Credentials username={member.username} password={changed} slug={slug} onDone={onClose} />
            </>
        )
    }

    return (
        <>
            <DialogHeader className={HEADER}>
                <DialogTitle className="tracking-normal">تغییر رمز عبور</DialogTitle>
                <DialogDescription className="pf-body">
                    رمز تازه‌ای برای <bdi dir="ltr" className="font-mono">{member.username}</bdi> بگذارید یا بسازید. رمز قبلی از کار می‌افتد.
                </DialogDescription>
            </DialogHeader>
            {!isDirect(member) && (
                <p className="pf-caption text-muted-foreground">
                    این ادمین از لینک پنل نماینده‌ی خودش وارد می‌شود، نه لینک شما.
                </p>
            )}
            {blocked && (
                <p className="pf-body rounded-lg bg-amber-500/10 px-3 py-2 text-amber-700 dark:text-amber-400">
                    {member.held_by_upper
                        ? 'این ادمین را نماینده‌ی بالاتر قفل کرده است؛ تا باز شدن قفل نمی‌توان رمز را تغییر داد.'
                        : 'این ادمین قفل است. پیش از تغییر رمز، قفل را باز کنید.'}
                </p>
            )}
            <FieldBox id="rs-pw" label="رمز جدید">
                <PasswordField id="rs-pw" value={password} onChange={setPassword} />
            </FieldBox>
            <Buttons>
                <Button onClick={submit} disabled={saving || blocked}>
                    {saving && <Loader2 className="me-2 h-4 w-4 animate-spin" />}
                    تغییر رمز
                </Button>
                <Button variant="outline" onClick={onClose} disabled={saving}>
                    انصراف
                </Button>
            </Buttons>
        </>
    )
}

// ------------------------------------------------------------------ users

export function MemberUsersDialog({ member, onClose }: { member: ResellerMember | null; onClose: () => void }) {
    return (
        <Dialog open={member !== null} onOpenChange={(open) => !open && onClose()}>
            <DialogContent dir="rtl" lang="fa" className="profit-page max-w-2xl">
                {member && <UsersView key={member.admin_id} member={member} />}
            </DialogContent>
        </Dialog>
    )
}

type UserTone = 'online' | 'active' | 'inactive' | 'onhold'

function toneOf(user: ClientsOutput): UserTone {
    if (!user.status) return 'inactive'
    if (user.on_hold) return 'onhold'
    return lastOnlineInfo(user.online_at).online ? 'online' : 'active'
}

function UserStatus({ user }: { user: ClientsOutput }) {
    const tone = toneOf(user)
    if (tone === 'onhold') {
        return <Chip tone="info">در انتظار اولین اتصال{user.on_hold_days ? ` · اعتبار ${fa(user.on_hold_days)} روز` : ''}</Chip>
    }
    if (tone === 'inactive') return <Chip tone="bad">غیرفعال</Chip>
    if (tone === 'online') return <Chip tone="ok">آنلاین</Chip>
    return <Chip tone="muted">فعال</Chip>
}

function UserExpiry({ user }: { user: ClientsOutput }) {
    if (user.on_hold && !user.expiry_date_unix) return <span className="text-muted-foreground">پس از اولین اتصال</span>
    if (!user.expiry_date_unix) return <span className="text-muted-foreground">بدون انقضا</span>
    const info = formatExpiryWithDays(user.expiry_date_unix)
    const date = faDate(new Date(user.expiry_date_unix).toISOString())
    return (
        <span className={info.isExpired ? 'text-destructive' : info.daysLeft <= 7 ? 'text-amber-600 dark:text-amber-400' : undefined}>
            {date}
            <span className="pf-caption ms-1.5 text-muted-foreground">
                {info.isExpired ? `(${fa(Math.abs(info.daysLeft))} روز پیش)` : `(${fa(info.daysLeft)} روز مانده)`}
            </span>
        </span>
    )
}

function UsersView({ member }: { member: ResellerMember }) {
    const [users, setUsers] = useState<ClientsOutput[] | null>(null)
    const [error, setError] = useState<string | null>(null)
    const [query, setQuery] = useState('')

    useEffect(() => {
        let live = true
        resellerAPI
            .memberUsers(member.admin_id)
            .then((list) => live && setUsers(list))
            .catch((err) => live && setError(failure(err, 'دریافت کاربران انجام نشد')))
        return () => {
            live = false
        }
    }, [member.admin_id])

    const shown = useMemo(() => {
        const q = query.trim().toLowerCase()
        return (users ?? []).filter((u) => !q || u.username.toLowerCase().includes(q))
    }, [users, query])

    return (
        <>
            <DialogHeader className={HEADER}>
                <DialogTitle className="tracking-normal">
                    کاربران <bdi dir="ltr" className="font-mono">{member.username}</bdi>
                </DialogTitle>
                <DialogDescription className="pf-body">
                    فهرست فقط‌خواندنی؛ برای ویرایش، خود ادمین باید وارد پنل شود.
                </DialogDescription>
            </DialogHeader>

            {users === null && !error && (
                <div className="flex items-center justify-center py-10 text-muted-foreground">
                    <Loader2 className="h-6 w-6 animate-spin" />
                </div>
            )}
            {error && <p className="pf-body py-6 text-center text-destructive">{error}</p>}

            {users !== null && (
                <>
                    <div className="relative">
                        <Search className="pointer-events-none absolute start-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                        <Input
                            dir="rtl"
                            className="ps-10"
                            placeholder="جستجوی نام کاربری…"
                            value={query}
                            onChange={(e) => setQuery(e.target.value)}
                        />
                    </div>
                    <p className="pf-caption text-muted-foreground">
                        {query ? `${fa(shown.length)} از ${fa(users.length)} کاربر` : `${fa(users.length)} کاربر`}
                    </p>
                    {shown.length === 0 ? (
                        <p className="pf-body py-6 text-center text-muted-foreground">
                            {users.length === 0 ? 'این ادمین هنوز کاربری ندارد.' : 'کاربری با این نام پیدا نشد.'}
                        </p>
                    ) : (
                        <ul className="max-h-[52vh] divide-y overflow-y-auto rounded-xl border">
                            {shown.map((user) => (
                                <li key={`${user.uuid}-${user.username}`} className="space-y-2 px-3 py-3 sm:px-4">
                                    <div className="flex flex-wrap items-center justify-between gap-2">
                                        <span dir="ltr" className="min-w-0 truncate font-mono text-sm font-medium">
                                            {user.username}
                                        </span>
                                        <UserStatus user={user} />
                                    </div>
                                    <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-sm">
                                        <span className="text-muted-foreground">
                                            مصرف:{' '}
                                            <span className="text-foreground">
                                                <Num>{gbOf(user.used_data)}</Num> از{' '}
                                                {user.data_limit > 0 ? <Num>{gbOf(user.data_limit)}</Num> : 'نامحدود'}
                                                {user.data_limit > 0 && ' گیگ'}
                                            </span>
                                        </span>
                                        <span className="text-muted-foreground">
                                            انقضا: <span className="text-foreground"><UserExpiry user={user} /></span>
                                        </span>
                                    </div>
                                </li>
                            ))}
                        </ul>
                    )}
                </>
            )}
        </>
    )
}
