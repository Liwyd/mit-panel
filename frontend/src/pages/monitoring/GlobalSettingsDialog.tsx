import { useMemo, useState } from 'react'
import { toast } from 'sonner'
import { BellOff, Loader2, Trash2 } from 'lucide-react'
import { monitoringAPI } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import type { MonSettings, MonSettingsInput, MonSeverity } from '@/types'
import { Num } from '../profit/parts'
import { parseNumber } from '../profit/format'
import { dateTime, fnum, formatBytes } from './format'
import { useAsync } from './hooks'
import { EVENT_KINDS, kindLabel } from './meta'
import { Check, Empty, ErrorState, Help, NativeSelect, Tabs } from './parts'
import { draftOfRules, RuleEditor, ruleProblems, rulesOfDraft, type RuleDraft } from './RuleEditor'

type Section = 'settings' | 'rules' | 'silences' | 'storage'

interface Limit {
    min: number
    max: number
}

/** The bounds the API enforces on each integer setting. */
const LIMITS: Record<string, Limit> = {
    interval_s: { min: 2, max: 300 },
    top_interval_s: { min: 10, max: 3600 },
    docker_interval_s: { min: 10, max: 3600 },
    cooldown_min: { min: 1, max: 1440 },
    raw_hours: { min: 6, max: 720 },
    m1_days: { min: 1, max: 90 },
    m5_days: { min: 1, max: 365 },
    h1_days: { min: 7, max: 730 },
    procs_days: { min: 1, max: 90 },
    events_days: { min: 7, max: 730 },
    commands_days: { min: 7, max: 730 },
}

const GENERAL_FIELDS: { key: 'interval_s' | 'top_interval_s' | 'docker_interval_s'; label: string; hint: string }[] = [
    { key: 'interval_s', label: 'فاصله‌ی ارسال اطلاعات (ثانیه)', hint: 'هر چند ثانیه عامل یک نمونه می‌فرستد؛ کمتر یعنی نمودار دقیق‌تر و حجم داده‌ی بیشتر.' },
    { key: 'top_interval_s', label: 'فاصله‌ی گزارش پردازه‌ها (ثانیه)', hint: 'پرمصرف‌ترین پردازه‌ها.' },
    { key: 'docker_interval_s', label: 'فاصله‌ی گزارش Docker (ثانیه)', hint: 'وضعیت کانتینرها.' },
]

const RETENTION_FIELDS: { key: keyof MonSettings['retention']; label: string }[] = [
    { key: 'raw_hours', label: 'نمونه‌های خام (ساعت)' },
    { key: 'm1_days', label: 'میانگین ۱ دقیقه‌ای (روز)' },
    { key: 'm5_days', label: 'میانگین ۵ دقیقه‌ای (روز)' },
    { key: 'h1_days', label: 'میانگین ساعتی (روز)' },
    { key: 'procs_days', label: 'پردازه‌ها (روز)' },
    { key: 'events_days', label: 'رویدادها (روز)' },
    { key: 'commands_days', label: 'تاریخچه‌ی دستورها (روز)' },
]

const SEVERITIES: { key: MonSeverity; label: string }[] = [
    { key: 'info', label: 'اطلاع' },
    { key: 'warning', label: 'هشدار' },
    { key: 'critical', label: 'بحرانی' },
]

/** The general settings as the form holds them (numbers are text while typing). */
interface GeneralDraft {
    numbers: Record<string, string>
    notifyEnabled: boolean
    recovery: boolean
    severities: MonSeverity[]
}

function generalOf(s: MonSettings): GeneralDraft {
    return {
        numbers: {
            interval_s: String(s.interval_s),
            top_interval_s: String(s.top_interval_s),
            docker_interval_s: String(s.docker_interval_s),
            cooldown_min: String(s.notify.cooldown_min),
            ...Object.fromEntries(RETENTION_FIELDS.map((f) => [f.key, String(s.retention[f.key])])),
        },
        notifyEnabled: s.notify.enabled,
        recovery: s.notify.recovery,
        severities: [...s.notify.severities],
    }
}

function numberProblem(key: string, text: string): boolean {
    const limit = LIMITS[key]
    const n = parseNumber(text)
    return !Number.isInteger(n) || n < limit.min || n > limit.max
}

function NumberField({
    id,
    label,
    hint,
    value,
    onChange,
}: {
    id: string
    label: string
    hint?: string
    value: string
    onChange: (v: string) => void
}) {
    const limit = LIMITS[id]
    const bad = numberProblem(id, value)
    return (
        <label className="block space-y-1">
            <span className="pf-caption block text-muted-foreground">{label}</span>
            <Input dir="ltr" inputMode="numeric" value={value} onChange={(e) => onChange(e.target.value)} aria-invalid={bad} aria-label={label} />
            <span className={`pf-caption block ${bad ? 'text-destructive' : 'text-muted-foreground'}`}>
                {bad ? `عدد صحیح بین ${fnum(limit.min)} تا ${fnum(limit.max)}` : hint ?? `بین ${fnum(limit.min)} تا ${fnum(limit.max)}`}
            </span>
        </label>
    )
}

function GeneralPane({ settings, onSaved }: { settings: MonSettings; onSaved: () => void }) {
    const initial = useMemo(() => generalOf(settings), [settings])
    const [draft, setDraft] = useState<GeneralDraft>(initial)
    const [saving, setSaving] = useState(false)

    const dirty = JSON.stringify(draft) !== JSON.stringify(initial)
    const bad = Object.entries(draft.numbers).some(([key, text]) => numberProblem(key, text))
    const noSeverity = draft.notifyEnabled && draft.severities.length === 0
    const num = (key: string) => parseNumber(draft.numbers[key])
    const setNumber = (key: string, text: string) => setDraft((d) => ({ ...d, numbers: { ...d.numbers, [key]: text } }))

    const save = async () => {
        setSaving(true)
        try {
            const patch: MonSettingsInput = {
                interval_s: num('interval_s'),
                top_interval_s: num('top_interval_s'),
                docker_interval_s: num('docker_interval_s'),
                notify: {
                    enabled: draft.notifyEnabled,
                    recovery: draft.recovery,
                    severities: SEVERITIES.map((s) => s.key).filter((k) => draft.severities.includes(k)),
                    cooldown_min: num('cooldown_min'),
                },
                retention: Object.fromEntries(RETENTION_FIELDS.map((f) => [f.key, num(f.key)])),
            }
            await monitoringAPI.putSettings(patch)
            toast.success('تنظیمات پایش ذخیره شد؛ عامل‌ها در ارتباط بعدی آن را می‌گیرند')
            onSaved()
        } catch (error: unknown) {
            toast.error(error instanceof Error ? error.message : 'ذخیره انجام نشد')
        } finally {
            setSaving(false)
        }
    }

    return (
        <div className="space-y-6">
            <section className="space-y-3">
                <h3 className="pf-body font-bold">نمونه‌برداری عامل‌ها</h3>
                <div className="grid gap-x-4 gap-y-3 sm:grid-cols-3">
                    {GENERAL_FIELDS.map((f) => (
                        <NumberField key={f.key} id={f.key} label={f.label} hint={f.hint} value={draft.numbers[f.key]} onChange={(v) => setNumber(f.key, v)} />
                    ))}
                </div>
            </section>

            <section className="space-y-3">
                <h3 className="pf-body font-bold">اعلان تلگرام</h3>
                <div className="grid gap-3 sm:grid-cols-2">
                    <label className="flex cursor-pointer items-center gap-3 rounded-lg border border-border p-3">
                        <Check checked={draft.notifyEnabled} onChange={(on) => setDraft((d) => ({ ...d, notifyEnabled: on }))} label="ارسال اعلان" />
                        <span className="pf-body">ارسال اعلان به تلگرام</span>
                    </label>
                    <label className="flex cursor-pointer items-center gap-3 rounded-lg border border-border p-3">
                        <Check checked={draft.recovery} onChange={(on) => setDraft((d) => ({ ...d, recovery: on }))} label="پیام بازیابی" />
                        <span className="pf-body">ارسال پیام بازیابی</span>
                    </label>
                </div>
                <fieldset className="space-y-2">
                    <legend className="pf-caption text-muted-foreground">شدت‌هایی که به تلگرام می‌روند</legend>
                    <div className="flex flex-wrap gap-4">
                        {SEVERITIES.map((s) => (
                            <label key={s.key} className="flex cursor-pointer items-center gap-2">
                                <Check
                                    checked={draft.severities.includes(s.key)}
                                    onChange={(on) =>
                                        setDraft((d) => ({
                                            ...d,
                                            severities: on ? [...d.severities, s.key] : d.severities.filter((x) => x !== s.key),
                                        }))
                                    }
                                    label={s.label}
                                />
                                <span className="pf-body">{s.label}</span>
                            </label>
                        ))}
                    </div>
                </fieldset>
                <div className="max-w-xs">
                    <NumberField id="cooldown_min" label="فاصله‌ی دو اعلان یکسان (دقیقه)" value={draft.numbers.cooldown_min} onChange={(v) => setNumber('cooldown_min', v)} />
                </div>
                <Help>رویدادها در هر حال ثبت و در پنل دیده می‌شوند؛ این بخش فقط تعیین می‌کند چه چیزی به تلگرام برسد.</Help>
            </section>

            <section className="space-y-3">
                <h3 className="pf-body font-bold">نگهداری داده</h3>
                <div className="grid gap-x-4 gap-y-3 sm:grid-cols-3">
                    {RETENTION_FIELDS.map((f) => (
                        <NumberField key={f.key} id={f.key} label={f.label} value={draft.numbers[f.key]} onChange={(v) => setNumber(f.key, v)} />
                    ))}
                </div>
                <Help>کاهش مدت نگهداری فقط روی پاک‌سازی بعدی اثر می‌گذارد و داده‌ی حذف‌شده برنمی‌گردد.</Help>
            </section>

            {noSeverity && <p role="alert" className="pf-caption text-destructive">دست‌کم یک شدت را برای اعلان انتخاب کنید یا ارسال اعلان را خاموش کنید.</p>}
            <div className="flex justify-end gap-2">
                <Button variant="outline" disabled={!dirty || saving} onClick={() => setDraft(initial)}>
                    بازگردانی
                </Button>
                <Button disabled={!dirty || saving || bad} onClick={() => void save()} className="gap-2">
                    {saving && <Loader2 className="h-4 w-4 animate-spin" />}
                    ذخیره
                </Button>
            </div>
        </div>
    )
}

function RulesPane({ settings, onSaved }: { settings: MonSettings; onSaved: () => void }) {
    const initial = useMemo(() => draftOfRules(settings.rules), [settings])
    const [draft, setDraft] = useState<RuleDraft>(initial)
    const [saving, setSaving] = useState(false)

    const errors = ruleProblems(draft, settings.rules)
    // An empty field means "keep the stored value" here (every rule always has one).
    const sent = rulesOfDraft(draft, settings.rules)
    const dirty = JSON.stringify(sent) !== JSON.stringify(rulesOfDraft(initial, settings.rules))

    const save = async () => {
        setSaving(true)
        try {
            await monitoringAPI.putSettings({ rules: sent })
            toast.success('آستانه‌های هشدار ذخیره شد')
            onSaved()
        } catch (error: unknown) {
            toast.error(error instanceof Error ? error.message : 'ذخیره انجام نشد')
        } finally {
            setSaving(false)
        }
    }

    return (
        <div className="space-y-4">
            <RuleEditor mode="global" defaults={settings.rules} draft={draft} onChange={setDraft} />
            <Help>
                «پیام تلگرام» تعیین می‌کند هر هشدار چه چیزی بفرستد: همه پیام‌ها، فقط بحرانی (و برطرف‌شدنِ همان هشدار بحرانی) یا هیچ؛ در حالت «بدون پیام» هشدار باز هم در صفحه‌ی مانیتورینگ ثبت و نمایش داده می‌شود.
                آستانه‌ها و سطح پیام هر سرور را می‌توان در تب «تنظیمات» همان سرور بازنویسی کرد. زمان‌ها به دقیقه‌اند و هشدار وقتی ثبت می‌شود که شرط آن مدت پیوسته برقرار بماند.
            </Help>
            {errors.length > 0 && (
                <ul role="alert" className="pf-caption list-disc space-y-0.5 ps-5 text-destructive">
                    {[...new Set(errors)].map((e) => (
                        <li key={e}>{e}</li>
                    ))}
                </ul>
            )}
            <div className="flex justify-end gap-2">
                <Button variant="outline" disabled={!dirty || saving} onClick={() => setDraft(initial)}>
                    بازگردانی
                </Button>
                <Button disabled={!dirty || saving || errors.length > 0} onClick={() => void save()} className="gap-2">
                    {saving && <Loader2 className="h-4 w-4 animate-spin" />}
                    ذخیره
                </Button>
            </div>
        </div>
    )
}

const DURATIONS: { label: string; minutes: number }[] = [
    { label: '۳۰ دقیقه', minutes: 30 },
    { label: '۱ ساعت', minutes: 60 },
    { label: '۶ ساعت', minutes: 360 },
    { label: '۲۴ ساعت', minutes: 1440 },
    { label: '۷ روز', minutes: 10080 },
]

function SilencesPane({ servers }: { servers: { id: number; name: string }[] }) {
    const silences = useAsync(() => monitoringAPI.silences(), 'silences', { keepPrevious: true })
    const [server, setServer] = useState('')
    const [kind, setKind] = useState('')
    const [minutes, setMinutes] = useState('60')
    const [reason, setReason] = useState('')
    const [busy, setBusy] = useState(false)
    const names = useMemo(() => new Map(servers.map((s) => [s.id, s.name])), [servers])

    const create = async () => {
        setBusy(true)
        try {
            await monitoringAPI.createSilence({
                server_id: server ? Number(server) : null,
                kind: kind || null,
                minutes: Number(minutes),
                reason: reason.trim(),
            })
            toast.success('سکوت ثبت شد')
            setReason('')
            silences.reload()
        } catch (error: unknown) {
            toast.error(error instanceof Error ? error.message : 'ثبت سکوت انجام نشد')
        } finally {
            setBusy(false)
        }
    }

    const remove = (id: number) => {
        monitoringAPI
            .deleteSilence(id)
            .then(() => {
                toast.success('سکوت حذف شد')
                silences.reload()
            })
            .catch((error: unknown) => toast.error(error instanceof Error ? error.message : 'حذف انجام نشد'))
    }

    return (
        <div className="space-y-5">
            <div className="space-y-3 rounded-lg border border-border p-4">
                <p className="pf-body flex items-center gap-2 font-bold">
                    <BellOff className="h-4 w-4" />
                    سکوت جدید
                </p>
                <div className="grid gap-2 sm:grid-cols-3">
                    <NativeSelect label="سرور" value={server} onChange={setServer} className="w-full">
                        <option value="">همه‌ی سرورها</option>
                        {servers.map((s) => (
                            <option key={s.id} value={s.id}>{s.name}</option>
                        ))}
                    </NativeSelect>
                    <NativeSelect label="نوع هشدار" value={kind} onChange={setKind} className="w-full">
                        <option value="">همه‌ی انواع</option>
                        {EVENT_KINDS.map((k) => (
                            <option key={k} value={k}>{kindLabel(k)}</option>
                        ))}
                    </NativeSelect>
                    <NativeSelect label="مدت" value={minutes} onChange={setMinutes} className="w-full">
                        {DURATIONS.map((d) => (
                            <option key={d.minutes} value={d.minutes}>{d.label}</option>
                        ))}
                    </NativeSelect>
                </div>
                <div className="flex gap-2">
                    <Input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="دلیل (مثلاً: به‌روزرسانی برنامه‌ریزی‌شده)" maxLength={200} aria-label="دلیل" />
                    <Button onClick={() => void create()} disabled={busy} className="gap-2 shrink-0">
                        {busy && <Loader2 className="h-4 w-4 animate-spin" />}
                        ثبت
                    </Button>
                </div>
                <Help>سکوت فقط ارسال اعلان تلگرام را متوقف می‌کند؛ رویدادها همچنان ثبت و در پنل دیده می‌شوند.</Help>
            </div>

            {silences.error && !silences.data ? (
                <ErrorState message={silences.error} onRetry={silences.reload} compact />
            ) : silences.loading ? (
                <div className="h-16 animate-pulse rounded-lg bg-muted" />
            ) : (silences.data ?? []).length === 0 ? (
                <Empty>سکوتی فعال نیست.</Empty>
            ) : (
                <ul className="divide-y divide-border">
                    {(silences.data ?? []).map((s) => (
                        <li key={s.id} className="flex flex-wrap items-center justify-between gap-3 py-2.5">
                            <div className="min-w-0">
                                <p className="pf-body font-bold">
                                    {s.server_id === null ? 'همه‌ی سرورها' : names.get(s.server_id) ?? `سرور ${fnum(s.server_id)}`} · {s.kind ? kindLabel(s.kind) : 'همه‌ی انواع'}
                                </p>
                                <p className="pf-caption text-muted-foreground">
                                    تا {dateTime(s.ends_at)}
                                    {s.reason ? ` · ${s.reason}` : ''}
                                    {s.created_by ? ` · ${s.created_by}` : ''}
                                </p>
                            </div>
                            <Button variant="ghost" size="icon" aria-label="حذف سکوت" onClick={() => remove(s.id)}>
                                <Trash2 className="h-4 w-4 text-destructive" />
                            </Button>
                        </li>
                    ))}
                </ul>
            )}
        </div>
    )
}

function StoragePane() {
    const storage = useAsync(() => monitoringAPI.storage(), 'storage')
    if (storage.error && !storage.data) return <ErrorState message={storage.error} onRetry={storage.reload} compact />
    if (storage.loading) return <div className="h-24 animate-pulse rounded-lg bg-muted" />
    const tables = storage.data?.tables ?? []
    const db = storage.data?.db_bytes ?? null
    const wal = storage.data?.wal_bytes ?? null
    return (
        <div className="space-y-3">
            {tables.length === 0 ? (
                <Empty>آماری از فضای ذخیره‌سازی گزارش نشده است.</Empty>
            ) : (
                <ul className="divide-y divide-border">
                    {tables.map((t) => (
                        <li key={t.table} className="flex items-center justify-between gap-3 py-2">
                            <Num className="pf-body font-bold">{t.table}</Num>
                            <span className="pf-caption text-muted-foreground">
                                <Num>{fnum(t.rows)}</Num> ردیف{t.bytes != null ? <> · <Num>{formatBytes(t.bytes)}</Num></> : null}
                            </span>
                        </li>
                    ))}
                </ul>
            )}
            {db !== null && (
                <p className="pf-body font-bold">
                    اندازه‌ی پایگاه‌داده: <Num>{formatBytes(db)}</Num>
                    {wal !== null && wal > 0 && <span className="pf-caption font-normal text-muted-foreground"> · فایل WAL: <Num>{formatBytes(wal)}</Num></span>}
                </p>
            )}
        </div>
    )
}

/** Global thresholds, notifications and retention, plus silences and storage use. */
export function GlobalSettingsDialog({
    open,
    onOpenChange,
    servers,
}: {
    open: boolean
    onOpenChange: (open: boolean) => void
    servers: { id: number; name: string }[]
}) {
    const [section, setSection] = useState<Section>('settings')
    const settings = useAsync(() => monitoringAPI.getSettings(), 'settings', { enabled: open })
    return (
        <Dialog open={open} onOpenChange={onOpenChange}>
            <DialogContent dir="rtl" lang="fa" className="profit-page max-w-3xl">
                <DialogHeader>
                    <DialogTitle className="text-start">تنظیمات پایش زیرساخت</DialogTitle>
                    <DialogDescription className="text-start">آستانه‌ها، اعلان‌ها و نگهداری داده برای همه‌ی سرورها، و سکوت موقت هشدارها.</DialogDescription>
                </DialogHeader>
                <Tabs
                    label="بخش‌های تنظیمات"
                    value={section}
                    onChange={setSection}
                    tabs={[
                        { key: 'settings', label: 'تنظیمات عمومی' },
                        { key: 'rules', label: 'آستانه‌های هشدار' },
                        { key: 'silences', label: 'سکوت هشدارها' },
                        { key: 'storage', label: 'فضای ذخیره‌سازی' },
                    ]}
                />
                {(section === 'settings' || section === 'rules') &&
                    (settings.error && !settings.data ? (
                        <ErrorState message={settings.error} onRetry={settings.reload} compact />
                    ) : settings.data ? (
                        section === 'settings' ? (
                            <GeneralPane key={JSON.stringify(settings.data)} settings={settings.data} onSaved={settings.reload} />
                        ) : (
                            <RulesPane key={JSON.stringify(settings.data)} settings={settings.data} onSaved={settings.reload} />
                        )
                    ) : (
                        <div className="h-40 animate-pulse rounded-lg bg-muted" aria-busy="true" />
                    ))}
                {section === 'silences' && <SilencesPane servers={servers} />}
                {section === 'storage' && <StoragePane />}
            </DialogContent>
        </Dialog>
    )
}
