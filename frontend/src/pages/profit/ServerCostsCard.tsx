import type { ProfitSelected } from '@/lib/api'
import { SectionCard, Num } from './parts'
import { fa, faFactor } from './format'
import { quoteTime, renewalStatusLabel } from '@/lib/renewal-format'
import { Button } from '@/components/ui/button'

export function ServerCostsCard({ selected, onEdit }: { selected: ProfitSelected; onEdit: () => void }) {
    const costs = selected.server_costs
    if (!costs) return null
    return (
        <SectionCard title="هزینه سرورها و هزینه ثابت" subtitle={selected.label_fa} action={
            <Button size="sm" variant="outline" onClick={onEdit}>ویرایش هزینه ثابت دستی</Button>
        }>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                {[
                    ['هزینه ثبت‌شده سرورها', selected.server_actual_cost],
                    ['برآورد تمدیدهای آینده', selected.server_estimated_cost],
                    ['هزینه ثابت دستی', selected.manual_fixed_cost],
                    ['مجموع هزینه ثابت', selected.fixed_cost],
                ].map(([label, amount]) => (
                    <div key={label} className="rounded-md border p-3">
                        <p className="pf-caption text-muted-foreground">{label}</p>
                        <p className="font-bold"><Num>{fa(Number(amount))}</Num> تومان</p>
                    </div>
                ))}
            </div>
            <p className="pf-caption text-muted-foreground">
                سود خالص نمایش‌داده‌شده در ماه جاری شامل برآورد تمدیدهای آینده است. سود خالص بدون برآورد
                {' '}<bdi className="font-bold">{fa(selected.actual_net_profit)}</bdi> تومان است. موارد در انتظار نرخ در مجموع نیستند.
            </p>
            {costs.pending_count > 0 && (
                <p className="pf-body text-amber-700 dark:text-amber-300">
                    <Num>{fa(costs.pending_count)}</Num> هزینه در انتظار نرخ ارز است و هنوز در مجموع محاسبه نشده است.
                </p>
            )}
            {costs.items.length === 0 ? (
                <p className="pf-body text-muted-foreground">تمدید سروری در این ماه ثبت نشده است.</p>
            ) : (
                <div className="overflow-x-auto">
                    <table className="w-full text-start text-sm">
                        <thead className="text-muted-foreground">
                            <tr>{['سرور', 'تاریخ تمدید', 'مبلغ', 'نرخ تومان', 'هزینه تومان', 'وضعیت'].map((h) => <th key={h} className="whitespace-nowrap p-2 text-start">{h}</th>)}</tr>
                        </thead>
                        <tbody>
                            {costs.items.map((item) => (
                                <tr key={`${item.server_id}-${item.renewal_date}`} className="border-t">
                                    <td className="p-2 font-bold">{item.server_name}</td>
                                    <td className="p-2"><bdi>{item.renewal_date}</bdi></td>
                                    <td className="p-2"><Num>{faFactor(item.amount)}</Num> <bdi>{item.currency}</bdi></td>
                                    <td className="p-2">
                                        {item.rate_toman !== null ? <Num>{faFactor(item.rate_toman)}</Num> :
                                            item.estimate_rate_toman != null ? <><Num>{faFactor(item.estimate_rate_toman)}</Num> <span className="pf-caption">برآوردی</span></> : '—'}
                                        {item.quote_at && <p className="pf-caption text-muted-foreground">زمان نرخ: {quoteTime(item.quote_at)}</p>}
                                        {item.quote_fetched_at && <p className="pf-caption text-muted-foreground">دریافت: {quoteTime(item.quote_fetched_at)}</p>}
                                        {item.estimate_quote_at && <p className="pf-caption text-muted-foreground">زمان نرخ برآورد: {quoteTime(item.estimate_quote_at)}</p>}
                                        {item.estimate_fetched_at && <p className="pf-caption text-muted-foreground">دریافت نرخ: {quoteTime(item.estimate_fetched_at)}</p>}
                                    </td>
                                    <td className="p-2">{item.cost_toman !== null ? <><Num>{fa(item.cost_toman)}</Num> تومان</> :
                                        item.estimated_cost_toman != null ? <><Num>{fa(item.estimated_cost_toman)}</Num> تومان <span className="pf-caption">برآوردی</span></> :
                                            item.status === 'pending' ? 'در انتظار نرخ' : '—'}</td>
                                    <td className="p-2">{renewalStatusLabel[item.status] ?? item.status}</td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            )}
        </SectionCard>
    )
}
