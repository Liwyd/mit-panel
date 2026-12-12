import { Input } from '@/components/ui/input'
import type { MonRuleValues } from '@/types'
import { parseNumber } from '../profit/format'
import { fnum } from './format'
import { kindLabel } from './meta'
import { Check, NativeSelect } from './parts'

/**
 * Alert-rule values as the form holds them: {rule: {parameter: text}}.
 * Numbers are text while typing; a switch is "true" or "false"; "" means the
 * parameter is not set (a server override then inherits the global value).
 */
export type RuleDraft = Record<string, Record<string, string>>

const MAX_VALUE = 1_000_000

const PARAM_LABELS: Record<string, string> = {
    enabled: 'فعال',
    warn_beats: 'هشدار پس از این تعداد ضربان از دست‌رفته',
    crit_min: 'بحرانی پس از (دقیقه)',
    warn_pct: 'آستانه‌ی هشدار (٪)',
    warn_min: 'هشدار پس از ماندن (دقیقه)',
    crit_pct: 'آستانه‌ی بحرانی (٪)',
    recover_pct: 'آستانه‌ی بازیابی (٪)',
    recover_min: 'بازیابی پس از ماندن (دقیقه)',
    warn_mb: 'هشدار: آزاد کمتر از (مگابایت)',
    crit_mb: 'بحرانی: آزاد کمتر از (مگابایت)',
    warn_some60: 'هشدار: فشار some در ۶۰ ثانیه (٪)',
    crit_full60: 'بحرانی: فشار full در ۶۰ ثانیه (٪)',
    warn_pps: 'هشدار: صفحه در ثانیه',
    mem_gb: 'حداقل RAM برای انتظار Swap (گیگابایت)',
    resolve_min: 'بسته شدن خودکار پس از (دقیقه)',
    crit_avail_gb: 'بحرانی: فضای آزاد کمتر از (گیگابایت)',
    inode_pct: 'آستانه‌ی inode (٪)',
    warn_days: 'هشدار (روز)',
    recover_days: 'بازیابی (روز)',
    min_hours: 'حداقل داده‌ی لازم (ساعت)',
    warn_per_s: 'هشدار: خطا در ثانیه',
    median_x: 'چند برابر میانه‌ی عادی',
    count: 'تعداد راه‌اندازی مجدد',
    window_min: 'در بازه‌ی (دقیقه)',
    stable_min: 'پایدار پس از (دقیقه)',
    fails: 'شکست پیاپی تا هشدار',
    recover_oks: 'موفقیت پیاپی تا بازیابی',
    down_min: 'قطع بودن بیش از (دقیقه)',
    crit_days: 'بحرانی (روز)',
}

/** Parameters whose meaning depends on the rule they belong to. */
const KIND_PARAM_LABELS: Record<string, string> = {
    'mem_low.warn_pct': 'هشدار: حافظه‌ی در دسترس کمتر از (٪)',
    'mem_low.crit_pct': 'بحرانی: حافظه‌ی در دسترس کمتر از (٪)',
    'mem_low.recover_pct': 'بازیابی: حافظه‌ی در دسترس بیشتر از (٪)',
    'cert_expiry.warn_days': 'هشدار: روز مانده تا انقضا',
    'cert_expiry.crit_days': 'بحرانی: روز مانده تا انقضا',
    'disk_growth.warn_days': 'هشدار: پر شدن دیسک تا (روز)',
    'disk_growth.recover_days': 'بازیابی: پر شدن دیسک بعد از (روز)',
    'agent_offline.crit_min': 'بحرانی: قطع بودن بیش از (دقیقه)',
    'disk_full.warn_min': 'هشدار پس از ماندن (دقیقه)',
}

export function paramLabel(kind: string, param: string): string {
    return KIND_PARAM_LABELS[`${kind}.${param}`] ?? PARAM_LABELS[param] ?? param
}

export function draftOfRules(values: MonRuleValues | null | undefined): RuleDraft {
    const out: RuleDraft = {}
    for (const [kind, params] of Object.entries(values ?? {})) {
        out[kind] = {}
        for (const [param, value] of Object.entries(params ?? {})) out[kind][param] = String(value)
    }
    return out
}

/**
 * The values to send. Parameters left empty are dropped; with `defaults` a
 * parameter's type (number or switch) follows the global rule it overrides.
 */
export function rulesOfDraft(draft: RuleDraft, defaults: MonRuleValues): MonRuleValues {
    const out: MonRuleValues = {}
    for (const [kind, params] of Object.entries(draft)) {
        const known = defaults[kind]
        if (!known) continue
        for (const [param, text] of Object.entries(params)) {
            if (text === '' || !(param in known)) continue
            const value = typeof known[param] === 'boolean' ? text === 'true' : parseNumber(text)
            if (typeof value === 'number' && !Number.isFinite(value)) continue
            ;(out[kind] ??= {})[param] = value
        }
    }
    return out
}

export function ruleProblems(draft: RuleDraft, defaults: MonRuleValues): string[] {
    const out: string[] = []
    for (const [kind, params] of Object.entries(draft)) {
        const known = defaults[kind]
        if (!known) continue
        for (const [param, text] of Object.entries(params)) {
            if (text === '' || typeof known[param] === 'boolean') continue
            const n = parseNumber(text)
            if (!Number.isFinite(n) || n < 0 || n > MAX_VALUE) {
                out.push(`«${paramLabel(kind, param)}» در «${kindLabel(kind)}» باید عددی بین ۰ تا ${fnum(MAX_VALUE)} باشد.`)
            }
        }
    }
    return out
}

/**
 * One collapsible group per alert rule. `global` edits the panel-wide values
 * (every parameter always has a value); `override` edits one server's
 * overrides, where an empty field inherits the global value shown as hint.
 */
export function RuleEditor({
    defaults,
    draft,
    onChange,
    mode,
}: {
    defaults: MonRuleValues
    draft: RuleDraft
    onChange: (next: RuleDraft) => void
    mode: 'global' | 'override'
}) {
    const set = (kind: string, param: string, text: string) =>
        onChange({ ...draft, [kind]: { ...(draft[kind] ?? {}), [param]: text } })

    return (
        <div className="divide-y divide-border rounded-lg border border-border">
            {Object.entries(defaults).map(([kind, params]) => {
                const mine = draft[kind] ?? {}
                const changed = Object.values(mine).filter((v) => v !== '').length
                const off = mode === 'global' && mine.enabled === 'false'
                return (
                    <details key={kind} className="group">
                        <summary className="pf-body flex cursor-pointer list-none items-center justify-between gap-3 px-4 py-3 font-bold [&::-webkit-details-marker]:hidden">
                            <span>{kindLabel(kind)}</span>
                            <span className="pf-caption font-normal text-muted-foreground">
                                {mode === 'override' && changed > 0 ? `${fnum(changed)} مقدار اختصاصی` : off ? 'غیرفعال' : ''}
                            </span>
                        </summary>
                        <div className="grid gap-x-4 gap-y-3 border-t border-border px-4 py-3 sm:grid-cols-2">
                            {Object.entries(params).map(([param, def]) => {
                                const label = paramLabel(kind, param)
                                const value = mine[param] ?? ''
                                if (typeof def === 'boolean') {
                                    return mode === 'global' ? (
                                        <label key={param} className="flex cursor-pointer items-center gap-3 rounded-lg border border-border p-3">
                                            <Check checked={value === 'true'} onChange={(on) => set(kind, param, String(on))} label={`${kindLabel(kind)}: ${label}`} />
                                            <span className="pf-body">{label}</span>
                                        </label>
                                    ) : (
                                        <label key={param} className="block space-y-1">
                                            <span className="pf-caption block text-muted-foreground">{label}</span>
                                            <NativeSelect label={`${kindLabel(kind)}: ${label}`} value={value} onChange={(v) => set(kind, param, v)} className="w-full">
                                                <option value="">مطابق تنظیم عمومی ({def ? 'روشن' : 'خاموش'})</option>
                                                <option value="true">روشن</option>
                                                <option value="false">خاموش</option>
                                            </NativeSelect>
                                        </label>
                                    )
                                }
                                const bad = value !== '' && !(Number.isFinite(parseNumber(value)) && parseNumber(value) >= 0 && parseNumber(value) <= MAX_VALUE)
                                return (
                                    <label key={param} className="block space-y-1">
                                        <span className="pf-caption block text-muted-foreground">{label}</span>
                                        <Input
                                            dir="ltr"
                                            inputMode="decimal"
                                            value={value}
                                            placeholder={mode === 'override' ? `عمومی: ${def}` : String(def)}
                                            aria-label={`${kindLabel(kind)}: ${label}`}
                                            aria-invalid={bad}
                                            onChange={(e) => set(kind, param, e.target.value)}
                                        />
                                    </label>
                                )
                            })}
                        </div>
                    </details>
                )
            })}
        </div>
    )
}
