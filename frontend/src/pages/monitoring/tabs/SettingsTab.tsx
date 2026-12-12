import { useMemo, useState } from 'react'
import { toast } from 'sonner'
import { BellRing, Loader2, Plus, Trash2, X } from 'lucide-react'
import { monitoringAPI } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'
import type { MonRuleValues, MonServerConfig, MonServerConfigInput } from '@/types'
import { Num, SectionCard } from '../../profit/parts'
import { parseNumber } from '../../profit/format'
import { fnum } from '../format'
import { useAsync } from '../hooks'
import { SERVICE_SUGGESTIONS } from '../meta'
import { Banner, ErrorState, Help, NativeSelect } from '../parts'
import { draftOfRules, RuleEditor, ruleProblems, rulesOfDraft, type RuleDraft } from '../RuleEditor'
import type { TabProps } from '../tabTypes'

/** Where the "this server's alert settings" shortcut at the top of the tab lands. */
const RULES_ANCHOR = 'server-alert-overrides'

interface CheckRow {
    id: string
    type: 'tcp' | 'http'
    target: string
    timeout: string
}

interface FormState {
    role: string
    location: string
    services: string[]
    checks: CheckRow[]
    certPaths: string[]
    ifaces: string[]
    overrides: RuleDraft
    nodeIds: string[]
}

const ROLES = ['master', 'node', 'panel', 'bot', 'database', 'other']
const SERVICE_RE = /^[A-Za-z0-9@:._-]{1,128}$/
const CHECK_ID_RE = /^[A-Za-z0-9._-]{1,64}$/
const HOSTPORT_RE = /^(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]{1,253}):(\d{1,5})$/
const IFACE_RE = /^[A-Za-z0-9._:@-]{1,64}$/
const PATH_RE = /^\/[A-Za-z0-9._/@+=,~-]{1,500}$/
const NODE_ID_RE = /^\d{1,9}(:\d{1,9})?$/

function initialForm(config: MonServerConfig): FormState {
    return {
        role: config.role ?? '',
        location: config.location ?? '',
        services: [...(config.services ?? [])],
        checks: (config.checks ?? []).map((c) => ({ id: c.id, type: c.type, target: c.target, timeout: String(c.timeout_ms) })),
        certPaths: [...(config.cert_paths ?? [])],
        ifaces: [...(config.ifaces ?? [])],
        overrides: draftOfRules(config.overrides),
        nodeIds: [...(config.marzban_node_ids ?? [])],
    }
}

/**
 * What the form would send; also what "unchanged" is measured against. The
 * overrides are included only once the global rules are known, since their
 * types come from there (leaving the key out leaves them as stored).
 */
function payloadOf(form: FormState, rules: MonRuleValues | null): MonServerConfigInput {
    const clean = (list: string[]) => list.map((v) => v.trim()).filter(Boolean)
    return {
        role: form.role.trim(),
        location: form.location.trim(),
        services: clean(form.services),
        checks: form.checks.map((c) => ({ id: c.id.trim(), type: c.type, target: c.target.trim(), timeout_ms: parseNumber(c.timeout) })),
        cert_paths: clean(form.certPaths),
        ifaces: clean(form.ifaces),
        marzban_node_ids: clean(form.nodeIds),
        ...(rules ? { overrides: rulesOfDraft(form.overrides, rules) } : {}),
    }
}

function problems(form: FormState, rules: MonRuleValues | null): string[] {
    const out: string[] = []
    const ids = new Set<string>()
    for (const c of form.checks) {
        const id = c.id.trim()
        const target = c.target.trim()
        if (!id) out.push('هر بررسی به یک شناسه نیاز دارد.')
        else if (!CHECK_ID_RE.test(id)) out.push(`شناسه‌ی «${id}» فقط می‌تواند حروف انگلیسی، عدد، نقطه، خط تیره و زیرخط باشد.`)
        else if (ids.has(id)) out.push(`شناسه‌ی «${id}» تکراری است.`)
        ids.add(id)
        if (!target) out.push(`مقصد بررسی «${id || '؟'}» خالی است.`)
        else if (c.type === 'tcp') {
            const m = HOSTPORT_RE.exec(target)
            if (!m || Number(m[2]) < 1 || Number(m[2]) > 65535) out.push(`مقصد TCP «${target}» باید به شکل host:port باشد.`)
        } else if (!/^https?:\/\/[^\s/]+\S*$/.test(target)) out.push(`مقصد HTTP «${target}» باید با http:// یا https:// شروع شود.`)
        const t = parseNumber(c.timeout)
        if (!Number.isInteger(t) || t < 100 || t > 30000) out.push(`مهلت بررسی «${id || '؟'}» باید عددی صحیح بین ۱۰۰ تا ۳۰۰۰۰ میلی‌ثانیه باشد.`)
    }
    for (const svc of form.services) if (svc.trim() && !SERVICE_RE.test(svc.trim())) out.push(`نام سرویس «${svc}» معتبر نیست.`)
    for (const p of form.certPaths) {
        const path = p.trim()
        if (path && (!PATH_RE.test(path) || path.split('/').includes('..'))) out.push(`مسیر «${path}» باید مطلق و بدون .. باشد.`)
    }
    for (const i of form.ifaces) if (i.trim() && !IFACE_RE.test(i.trim())) out.push(`نام رابط «${i}» معتبر نیست.`)
    for (const n of form.nodeIds) if (n.trim() && !NODE_ID_RE.test(n.trim())) out.push(`شناسه‌ی نود «${n}» باید به شکل «شناسه‌ی پنل:شناسه‌ی نود» یا فقط «شناسه‌ی نود» باشد.`)
    if (rules) out.push(...ruleProblems(form.overrides, rules))
    return out
}

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
    return (
        <label className="block space-y-1.5">
            <span className="pf-body block font-bold">{label}</span>
            {children}
            {hint && <span className="pf-caption block text-muted-foreground">{hint}</span>}
        </label>
    )
}

function StringList({ values, onChange, placeholder, addLabel }: { values: string[]; onChange: (v: string[]) => void; placeholder: string; addLabel: string }) {
    return (
        <div className="space-y-2">
            {values.map((value, i) => (
                <div key={i} className="flex gap-2">
                    <Input
                        dir="ltr"
                        value={value}
                        placeholder={placeholder}
                        aria-label={`${addLabel} ${fnum(i + 1)}`}
                        onChange={(e) => onChange(values.map((v, j) => (j === i ? e.target.value : v)))}
                    />
                    <Button type="button" variant="ghost" size="icon" aria-label="حذف" onClick={() => onChange(values.filter((_, j) => j !== i))}>
                        <Trash2 className="h-4 w-4 text-destructive" />
                    </Button>
                </div>
            ))}
            <Button type="button" variant="outline" size="sm" className="gap-1.5" onClick={() => onChange([...values, ''])}>
                <Plus className="h-3.5 w-3.5" />
                {addLabel}
            </Button>
        </div>
    )
}

function ConfigForm({
    config,
    serverId,
    rules,
    rulesError,
    suggestedIface,
    onRetryRules,
    onSaved,
}: {
    config: MonServerConfig
    serverId: number
    /** The global rules (null until loaded): the overrides are edited against them. */
    rules: MonRuleValues | null
    rulesError: string | null
    suggestedIface: string | null
    onRetryRules: () => void
    onSaved: () => void
}) {
    const initial = useMemo(() => initialForm(config), [config])
    const [form, setForm] = useState<FormState>(initial)
    const [serviceDraft, setServiceDraft] = useState('')
    const [saving, setSaving] = useState(false)

    const patch = (part: Partial<FormState>) => setForm((f) => ({ ...f, ...part }))
    const errors = problems(form, rules)
    const dirty = JSON.stringify(payloadOf(form, rules)) !== JSON.stringify(payloadOf(initial, rules))

    const addService = (raw: string) => {
        const name = raw.trim().replace(/\.service$/, '')
        if (!name) return
        if (!SERVICE_RE.test(`${name}.service`) || name.length > 120) {
            toast.error('نام سرویس نامعتبر است')
            return
        }
        if (!form.services.some((s) => s.replace(/\.service$/, '') === name)) patch({ services: [...form.services, `${name}.service`] })
        setServiceDraft('')
    }

    const save = async () => {
        setSaving(true)
        try {
            await monitoringAPI.putConfig(serverId, payloadOf(form, rules))
            toast.success('تنظیمات سرور ذخیره شد؛ عامل در ارتباط بعدی آن را می‌گیرد')
            onSaved()
        } catch (error: unknown) {
            toast.error(error instanceof Error ? error.message : 'ذخیره انجام نشد')
        } finally {
            setSaving(false)
        }
    }

    const suggestions = SERVICE_SUGGESTIONS.filter((s) => !form.services.some((x) => x.replace(/\.service$/, '') === s))
    const ownValues = Object.values(form.overrides).reduce((n, params) => n + Object.values(params).filter((v) => v !== '').length, 0)
    const jumpToRules = () => {
        const target = document.getElementById(RULES_ANCHOR)
        target?.scrollIntoView({ behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' })
        target?.querySelector('details')?.setAttribute('open', '')
    }

    return (
        <div className="space-y-5 md:space-y-6">
            <Banner
                tone="info"
                icon={<BellRing className="h-4 w-4" />}
                action={
                    <Button size="sm" variant="outline" onClick={jumpToRules} className="gap-2">
                        تنظیم هشدارهای این سرور
                    </Button>
                }
            >
                آستانه و سطح پیام تلگرام هر هشدار را می‌توان فقط برای همین سرور عوض کرد
                {ownValues > 0 ? ` (اکنون ${fnum(ownValues)} مقدار اختصاصی دارد)` : ''}؛ مقدار مؤثر کنار هر فیلد نوشته شده است.
            </Banner>
            <SectionCard title="مشخصات" subtitle="فقط برای نمایش و دسته‌بندی در پنل">
                <div className="grid gap-4 sm:grid-cols-2">
                    <Field label="نقش سرور">
                        <Input list="mon-roles" dir="ltr" value={form.role} onChange={(e) => patch({ role: e.target.value })} placeholder="master" maxLength={40} />
                        <datalist id="mon-roles">
                            {ROLES.map((r) => (
                                <option key={r} value={r} />
                            ))}
                        </datalist>
                    </Field>
                    <Field label="موقعیت">
                        <Input value={form.location} onChange={(e) => patch({ location: e.target.value })} placeholder="مثلاً آلمان، فرانکفورت" maxLength={60} />
                    </Field>
                </div>
            </SectionCard>

            <SectionCard title="سرویس‌های زیر نظر" subtitle="فقط همین فهرست روی سرور بررسی می‌شود (systemd)">
                <div className="flex flex-wrap gap-2">
                    {form.services.length === 0 && <span className="pf-body text-muted-foreground">هنوز سرویسی انتخاب نشده است.</span>}
                    {form.services.map((s) => (
                        <span key={s} className="inline-flex items-center gap-1.5 rounded-full border border-border bg-muted/50 py-1 pe-1.5 ps-3 text-xs font-bold">
                            <Num>{s}</Num>
                            <button type="button" aria-label={`حذف ${s}`} onClick={() => patch({ services: form.services.filter((x) => x !== s) })} className="rounded-full p-0.5 hover:bg-muted">
                                <X className="h-3.5 w-3.5" />
                            </button>
                        </span>
                    ))}
                </div>
                <div className="mt-3 flex gap-2">
                    <Input
                        dir="ltr"
                        value={serviceDraft}
                        placeholder="nginx"
                        aria-label="نام سرویس"
                        onChange={(e) => setServiceDraft(e.target.value)}
                        onKeyDown={(e) => {
                            if (e.key === 'Enter') {
                                e.preventDefault()
                                addService(serviceDraft)
                            }
                        }}
                    />
                    <Button type="button" variant="outline" className="gap-1.5" onClick={() => addService(serviceDraft)} disabled={!serviceDraft.trim()}>
                        <Plus className="h-4 w-4" />
                        افزودن
                    </Button>
                </div>
                {suggestions.length > 0 && (
                    <div className="mt-3 flex flex-wrap items-center gap-2">
                        <span className="pf-caption text-muted-foreground">پیشنهاد:</span>
                        {suggestions.map((s) => (
                            <button key={s} type="button" onClick={() => addService(s)} className="rounded-full border border-dashed border-border px-2.5 py-0.5 text-xs font-bold text-muted-foreground hover:border-solid hover:text-foreground">
                                + <Num>{s}</Num>
                            </button>
                        ))}
                    </div>
                )}
            </SectionCard>

            <SectionCard title="بررسی‌های سفارشی" subtitle="اتصال TCP یا درخواست HTTP روی خود سرور؛ بعد از ۳ شکست پیاپی هشدار می‌دهد">
                <div className="space-y-3">
                    {form.checks.map((c, i) => {
                        const set = (part: Partial<CheckRow>) => patch({ checks: form.checks.map((x, j) => (j === i ? { ...x, ...part } : x)) })
                        return (
                            <div key={i} className="grid grid-cols-2 gap-2 rounded-lg border border-border p-3 md:grid-cols-[10rem_7rem_1fr_7rem_auto]">
                                <Input dir="ltr" value={c.id} onChange={(e) => set({ id: e.target.value })} placeholder="xray-443" aria-label="شناسه" />
                                <NativeSelect label="نوع" value={c.type} onChange={(v) => set({ type: v === 'http' ? 'http' : 'tcp' })}>
                                    <option value="tcp">TCP</option>
                                    <option value="http">HTTP</option>
                                </NativeSelect>
                                <Input
                                    dir="ltr"
                                    className="col-span-2 md:col-span-1"
                                    value={c.target}
                                    onChange={(e) => set({ target: e.target.value })}
                                    placeholder={c.type === 'tcp' ? '127.0.0.1:443' : 'http://127.0.0.1:8000/'}
                                    aria-label="مقصد"
                                />
                                <Input dir="ltr" inputMode="numeric" value={c.timeout} onChange={(e) => set({ timeout: e.target.value })} aria-label="مهلت (میلی‌ثانیه)" placeholder="2000" />
                                <Button type="button" variant="ghost" size="icon" aria-label="حذف بررسی" onClick={() => patch({ checks: form.checks.filter((_, j) => j !== i) })}>
                                    <Trash2 className="h-4 w-4 text-destructive" />
                                </Button>
                            </div>
                        )
                    })}
                    <Button type="button" variant="outline" size="sm" className="gap-1.5" onClick={() => patch({ checks: [...form.checks, { id: '', type: 'tcp', target: '', timeout: '2000' }] })}>
                        <Plus className="h-3.5 w-3.5" />
                        بررسی جدید
                    </Button>
                </div>
                <Help>مهلت به میلی‌ثانیه است (۱۰۰ تا ۳۰۰۰۰). فقط به آدرس‌های روی همین سرور (مثل 127.0.0.1) وصل شوید.</Help>
            </SectionCard>

            <SectionCard title="مسیر گواهی‌های سفارشی" subtitle="گواهی‌های acme.sh و certbot خودکار پیدا می‌شوند؛ فقط فایل‌های دیگر را اینجا بدهید">
                <StringList values={form.certPaths} onChange={(certPaths) => patch({ certPaths })} placeholder="/etc/ssl/custom/fullchain.pem" addLabel="مسیر جدید" />
            </SectionCard>

            <SectionCard title="رابط‌های شبکه" subtitle="کدام رابط‌ها در ترافیک کل شمرده شوند؛ خالی یعنی همه (به‌جز lo، docker، veth، wg، tun و پل‌ها)">
                <StringList values={form.ifaces} onChange={(ifaces) => patch({ ifaces })} placeholder="eth0" addLabel="رابط جدید" />
                {suggestedIface && !form.ifaces.includes(suggestedIface) && (
                    <div className="mt-3 flex flex-wrap items-center gap-2">
                        <span className="pf-caption text-muted-foreground">رابط پیش‌فرض این سرور:</span>
                        <button
                            type="button"
                            onClick={() => patch({ ifaces: [...form.ifaces, suggestedIface] })}
                            className="rounded-full border border-dashed border-border px-2.5 py-0.5 text-xs font-bold text-muted-foreground hover:border-solid hover:text-foreground"
                        >
                            + <Num>{suggestedIface}</Num>
                        </button>
                    </div>
                )}
            </SectionCard>

            <div id={RULES_ANCHOR} className="scroll-mt-24">
                <SectionCard title="آستانه‌ها و پیام‌های اختصاصی این سرور" subtitle="هر مقدارِ پرشده، تنظیم عمومی را فقط برای همین سرور عوض می‌کند؛ خالی یعنی مطابق تنظیم عمومی">
                    {rulesError && !rules ? (
                        <ErrorState message={rulesError} onRetry={onRetryRules} compact />
                    ) : !rules ? (
                        <div className="h-24 animate-pulse rounded-lg bg-muted" aria-busy="true" />
                    ) : (
                        <RuleEditor mode="override" defaults={rules} draft={form.overrides} onChange={(overrides) => patch({ overrides })} />
                    )}
                </SectionCard>
            </div>

            <SectionCard title="نودهای مرزبان" subtitle="نودهایی که روی همین سرور اجرا می‌شوند؛ قطع شدنشان به نام این سرور هشدار می‌دهد">
                <StringList values={form.nodeIds} onChange={(nodeIds) => patch({ nodeIds })} placeholder="1:3" addLabel="نود جدید" />
                <Help>
                    شناسه را به شکل «شناسه‌ی پنل:شناسه‌ی نود» (مثلاً 1:3) یا فقط «شناسه‌ی نود» بنویسید. نودهای بدون سرور در بالای صفحه‌ی مانیتورینگ با همین شناسه
                    نمایش داده می‌شوند.
                </Help>
            </SectionCard>

            {errors.length > 0 && (
                <Banner tone="bad">
                    <ul className="list-disc space-y-0.5 ps-5">
                        {[...new Set(errors)].map((e) => (
                            <li key={e}>{e}</li>
                        ))}
                    </ul>
                </Banner>
            )}

            <div className={cn('sticky bottom-0 z-10 -mx-1 flex items-center justify-between gap-3 rounded-lg border border-border bg-card/95 p-3 backdrop-blur', !dirty && 'opacity-80')}>
                <span className="pf-body text-muted-foreground">{dirty ? 'تغییرات ذخیره‌نشده دارید.' : 'همه‌ی تغییرات ذخیره شده است.'}</span>
                <div className="flex gap-2">
                    <Button variant="outline" disabled={!dirty || saving} onClick={() => setForm(initial)}>
                        بازگردانی
                    </Button>
                    <Button disabled={!dirty || saving || errors.length > 0} onClick={() => void save()} className="gap-2">
                        {saving && <Loader2 className="h-4 w-4 animate-spin" />}
                        ذخیره
                    </Button>
                </div>
            </div>
        </div>
    )
}

export function SettingsTab({ detail, onChanged }: TabProps) {
    const config = useAsync(() => monitoringAPI.getConfig(detail.id), `config:${detail.id}`)
    const global = useAsync(() => monitoringAPI.getSettings(), 'settings')

    const effective = config.data ?? (config.error ? detail.config : null)

    if (!effective) {
        return config.error ? (
            <ErrorState message={config.error} onRetry={config.reload} />
        ) : (
            <div className="space-y-5" aria-busy="true">
                {Array.from({ length: 3 }, (_, i) => (
                    <div key={i} className="h-40 animate-pulse rounded-card bg-muted" />
                ))}
            </div>
        )
    }

    return (
        <ConfigForm
            key={`${JSON.stringify(effective)}:${global.data ? 1 : 0}`}
            config={effective}
            serverId={detail.id}
            rules={global.data?.rules ?? null}
            rulesError={global.error}
            suggestedIface={detail.static?.ifaces_default ?? null}
            onRetryRules={global.reload}
            onSaved={() => {
                config.reload()
                onChanged()
            }}
        />
    )
}
