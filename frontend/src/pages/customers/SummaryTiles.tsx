import type { CustomerHealth, CustomersReport } from '@/lib/api'
import { Card } from '@/components/ui/card'
import { cn } from '@/lib/utils'
import { fa } from '../profit/format'
import { Num } from '../profit/parts'
import { signed } from './customerData'

interface Group {
    label: string
    keys: CustomerHealth[]
    tone?: 'up' | 'down'
}

const GROUPS: Group[] = [
    { label: 'رشد', keys: ['growth', 'strong_growth'], tone: 'up' },
    { label: 'پایدار', keys: ['stable'] },
    { label: 'افت', keys: ['drop', 'severe_drop'], tone: 'down' },
    { label: 'ریسک ریزش', keys: ['churn_risk'], tone: 'down' },
    { label: 'غیرفعال', keys: ['inactive'], tone: 'down' },
    { label: 'جدید و بازگشته', keys: ['new', 'returned'] },
]

function Money({ value }: { value: number }) {
    return (
        <p
            className={cn(
                'mt-1 text-[1.375rem] font-black leading-snug',
                value > 0 && 'text-[color:var(--pf-positive)]',
                value < 0 && 'text-destructive'
            )}
        >
            <Num>{signed(value, fa(Math.abs(value)))}</Num>
            <span className="ms-1.5 text-[0.8125rem] font-normal text-muted-foreground">تومان</span>
        </p>
    )
}

/** Counts per health group (a tile filters the table to its group) and the two net changes. */
export function SummaryTiles({
    report,
    selected,
    onPick,
}: {
    report: CustomersReport
    selected: CustomerHealth[]
    onPick: (keys: CustomerHealth[]) => void
}) {
    const { counts } = report.summary
    return (
        <div className="grid grid-cols-2 gap-3 sm:gap-4 md:grid-cols-6">
            {GROUPS.map((group) => {
                const total = group.keys.reduce((sum, key) => sum + counts[key], 0)
                const active = group.keys.every((key) => selected.includes(key)) && selected.length === group.keys.length
                return (
                    <button
                        key={group.label}
                        type="button"
                        aria-pressed={active}
                        onClick={() => onPick(active ? [] : group.keys)}
                        className="text-start focus-visible:outline-none"
                    >
                        <Card
                            className={cn(
                                'min-w-0 p-4 transition-colors sm:p-5',
                                active && 'ring-2 ring-ring',
                                'hover:bg-muted/40'
                            )}
                        >
                            <p className="pf-caption text-muted-foreground">{group.label}</p>
                            <p
                                className={cn(
                                    'mt-1 text-[1.375rem] font-black leading-snug',
                                    total > 0 && group.tone === 'up' && 'text-[color:var(--pf-positive)]',
                                    total > 0 && group.tone === 'down' && 'text-destructive'
                                )}
                            >
                                <Num>{fa(total)}</Num>
                            </p>
                            <p className="pf-caption mt-1 text-muted-foreground">مشتری</p>
                        </Card>
                    </button>
                )
            })}
            <Card className="col-span-2 min-w-0 p-4 sm:p-5 md:col-span-3">
                <p className="pf-caption text-muted-foreground">تغییر خالص درآمد</p>
                <Money value={report.summary.net_revenue_change} />
                <p className="pf-caption mt-1 text-muted-foreground">
                    <Num>{`+${fa(report.summary.revenue_up_total)}`}</Num> / <Num>{`−${fa(Math.abs(report.summary.revenue_down_total))}`}</Num>
                </p>
            </Card>
            <Card className="col-span-2 min-w-0 p-4 sm:p-5 md:col-span-3">
                <p className="pf-caption text-muted-foreground">تغییر خالص سود</p>
                <Money value={report.summary.net_profit_change} />
                <p className="pf-caption mt-1 text-muted-foreground">پس از هزینه‌ی گیگ</p>
            </Card>
        </div>
    )
}
