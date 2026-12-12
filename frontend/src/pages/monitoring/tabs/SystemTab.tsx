import { Num, SectionCard } from '../../profit/parts'
import { DASH } from '../format'
import { Banner, Chip, Fact } from '../parts'
import type { TabProps } from '../tabTypes'

const CAPABILITIES: Record<string, string> = {
    psi: 'فشار منابع (PSI)',
    docker: 'Docker',
    systemd: 'systemd',
    certs: 'گواهی‌ها',
    cert_renew: 'تمدید گواهی',
    reboot: 'ری‌استارت',
}

function yesNo(value: boolean | null | undefined): string {
    return value === null || value === undefined ? DASH : value ? 'بله' : 'خیر'
}

export function SystemTab({ detail }: TabProps) {
    const info = detail.static
    const skew = detail.clock_skew_s ?? null
    const skewBad = skew !== null && Math.abs(skew) > 30
    return (
        <div className="space-y-5 md:space-y-6">
            <SectionCard title="مشخصات سیستم" subtitle="اطلاعات ثابتی که عامل هنگام شروع و هر ۶ ساعت گزارش می‌دهد">
                {!info ? (
                    <p className="pf-body py-6 text-center text-muted-foreground">هنوز مشخصات سیستم گزارش نشده است.</p>
                ) : (
                    <dl className="grid grid-cols-2 gap-x-6 gap-y-4 md:grid-cols-3 xl:grid-cols-4">
                        <Fact label="نام میزبان"><Num>{info.hostname ?? DASH}</Num></Fact>
                        <Fact label="سیستم‌عامل"><Num>{info.os ?? DASH}</Num></Fact>
                        <Fact label="هسته (kernel)"><Num>{info.kernel ?? DASH}</Num></Fact>
                        <Fact label="معماری"><Num>{info.arch ?? DASH}</Num></Fact>
                        <Fact label="پردازنده" className="col-span-2"><Num>{info.cpu_model ?? DASH}</Num></Fact>
                        <Fact label="مجازی‌سازی"><Num>{info.virt ?? DASH}</Num></Fact>
                        <Fact label="کنترل ازدحام TCP"><Num>{info.tcp_cc ?? DASH}</Num></Fact>
                        <Fact label="qdisc"><Num>{info.qdisc ?? DASH}</Num></Fact>
                        <Fact label="IPv4">{yesNo(info.ipv4)}</Fact>
                        <Fact label="IPv6">{yesNo(info.ipv6)}</Fact>
                        <Fact label="رابط پیش‌فرض"><Num>{info.ifaces_default ?? DASH}</Num></Fact>
                    </dl>
                )}
            </SectionCard>

            <SectionCard title="عامل (agent)">
                <dl className="grid grid-cols-2 gap-x-6 gap-y-4 md:grid-cols-3 xl:grid-cols-4">
                    <Fact label="نسخه"><Num>{detail.agent_version ?? DASH}</Num></Fact>
                    <Fact label="فاصله‌ی گزارش">{detail.interval_s ? <Num>{detail.interval_s} ثانیه</Num> : DASH}</Fact>
                    <Fact label="شناسه‌ی بوت" hint="با هر ری‌استارت واقعی سرور عوض می‌شود"><Num className="break-all text-sm">{detail.boot_id ?? DASH}</Num></Fact>
                    <Fact label="اختلاف ساعت با پنل" hint="ساعت عامل منهای ساعت پنل">
                        {skew === null ? DASH : <Num className={skewBad ? 'text-destructive' : undefined}>{skew > 0 ? '+' : ''}{skew} ثانیه</Num>}
                    </Fact>
                </dl>
                {skewBad && (
                    <div className="mt-4">
                        <Banner tone="warn">
                            ساعت این سرور بیش از ۳۰ ثانیه با پنل اختلاف دارد. نمودارها بر پایه‌ی زمان دریافت در پنل رسم می‌شوند، اما گواهی‌ها و لاگ‌ها ممکن است
                            جابه‌جا دیده شوند؛ همگام‌سازی NTP را بررسی کنید.
                        </Banner>
                    </div>
                )}
                <div className="mt-4">
                    <p className="pf-caption mb-2 text-muted-foreground">قابلیت‌های عامل</p>
                    <div className="flex flex-wrap gap-2">
                        {(detail.capabilities ?? []).length === 0 ? (
                            <span className="pf-body text-muted-foreground">گزارش نشده (احتمالاً عامل نسخه‌ی ۱)</span>
                        ) : (
                            (detail.capabilities ?? []).map((c) => (
                                <Chip key={c} tone="info">
                                    {CAPABILITIES[c] ?? c}
                                </Chip>
                            ))
                        )}
                    </div>
                </div>
            </SectionCard>
        </div>
    )
}
