import { StateChip } from './parts'
import type { MonServerDetail } from '@/types'

const XRAY_RE = /xray|marzban|sing-?box|x-ui|hysteria/i

type Tone = 'neutral' | 'good' | 'warn' | 'bad' | 'info'

/**
 * Five different questions, kept apart so a green dot never claims more than
 * was measured: is the host up, is the agent talking, is Docker answering, is
 * the proxy core (xray / Marzban node) healthy, do the custom checks pass.
 * With a silent agent the host is "unknown", not "up" and not "down".
 */
export function StatusChips({ detail }: { detail: MonServerDetail }) {
    const status = detail.status
    const live = status === 'online'

    const host: { tone: Tone; state: string; title: string } = live
        ? { tone: 'good', state: 'روشن', title: 'عامل همین الان گزارش می‌دهد، پس سرور روشن است' }
        : { tone: 'neutral', state: 'نامشخص', title: 'عامل ساکت است؛ نمی‌توان گفت سرور خاموش است یا فقط عامل متوقف شده' }

    const agent: { tone: Tone; state: string } =
        status === 'online'
            ? { tone: 'good', state: 'متصل' }
            : status === 'stale'
              ? { tone: 'warn', state: 'تأخیر' }
              : status === 'offline'
                ? { tone: 'bad', state: 'قطع' }
                : { tone: 'neutral', state: 'در انتظار' }

    const docker = detail.docker
    const dockerChip: { tone: Tone; state: string } = !docker
        ? { tone: 'neutral', state: 'بدون داده' }
        : docker.available
          ? { tone: live ? 'good' : 'neutral', state: live ? 'در دسترس' : 'آخرین وضعیت: در دسترس' }
          : { tone: 'warn', state: 'در دسترس نیست' }

    // The proxy core: containers or services that look like xray / Marzban.
    const core = [
        ...(docker?.containers ?? [])
            .filter((c) => XRAY_RE.test(c.name) || XRAY_RE.test(c.image ?? ''))
            .map((c) => ({ ok: c.state === 'running' && c.health !== 'unhealthy', name: c.name })),
        ...detail.services.filter((s) => XRAY_RE.test(s.name)).map((s) => ({ ok: s.active === 'active', name: s.name })),
    ]
    const coreChip: { tone: Tone; state: string; title?: string } =
        core.length === 0
            ? { tone: 'neutral', state: 'یافت نشد' }
            : core.every((c) => c.ok)
              ? { tone: live ? 'good' : 'neutral', state: live ? 'سالم' : 'آخرین وضعیت: سالم' }
              : { tone: 'bad', state: 'ناسالم', title: core.filter((c) => !c.ok).map((c) => c.name).join('، ') }

    const checks = detail.checks
    const checksChip: { tone: Tone; state: string; title?: string } =
        checks.length === 0
            ? { tone: 'neutral', state: 'تعریف نشده' }
            : checks.every((c) => c.ok)
              ? { tone: live ? 'good' : 'neutral', state: live ? 'همه موفق' : 'آخرین وضعیت: موفق' }
              : { tone: 'bad', state: 'شکست', title: checks.filter((c) => !c.ok).map((c) => c.id).join('، ') }

    return (
        <div className="flex flex-wrap gap-2" aria-label="وضعیت اجزا">
            <StateChip tone={host.tone} label="میزبان" state={host.state} title={host.title} />
            <StateChip tone={agent.tone} label="عامل" state={agent.state} />
            <StateChip tone={dockerChip.tone} label="Docker" state={dockerChip.state} />
            <StateChip tone={coreChip.tone} label="xray / نود" state={coreChip.state} title={coreChip.title} />
            <StateChip tone={checksChip.tone} label="بررسی‌های سفارشی" state={checksChip.state} title={checksChip.title} />
        </div>
    )
}
