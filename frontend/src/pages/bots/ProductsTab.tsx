import { useState } from 'react'
import { Plus, Edit2, Trash2, FolderPlus } from 'lucide-react'
import { BotAPI, BotCategory, BotPanel, BotProduct } from '@/lib/bots-api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Empty, ErrorBox, Field, Loading, Spinner, money, num, selectClass, useAction, useLoad } from './common'

interface ProductForm {
    name: string
    location: string
    volume: string
    days: string
    price: string
    category_id: string
}

export function ProductsTab({ api }: { api: BotAPI }) {
    const products = useLoad(() => api.get<BotProduct[]>('products'), [api])
    const categories = useLoad(() => api.get<BotCategory[]>('categories'), [api])
    const panels = useLoad(() => api.get<BotPanel[]>('panels'), [api])
    const [editing, setEditing] = useState<BotProduct | null>(null)
    const [open, setOpen] = useState(false)
    const [newCat, setNewCat] = useState('')
    const [catFilter, setCatFilter] = useState('')
    const act = useAction()

    // A product's Category is an id in the bot's category table. If the admin
    // deleted that category, the id is dead: show it instead of hiding it
    // behind the same dash as "no category".
    const catName = (id: string | null) => {
        if (!id) return '—'
        if (!categories.data) return '…'
        const cat = categories.data.find((c) => c.id === id)
        return cat ? cat.remark : '⚠️ دسته حذف‌شده'
    }
    const shown = (products.data || []).filter((p) => !catFilter || p.Category === catFilter)

    if (products.loading && !products.data) return <Loading />

    return (
        <div className="space-y-4">
            <ErrorBox error={products.error || categories.error || panels.error || act.error} />
            <Card>
                <CardHeader className="flex flex-row items-center justify-between gap-3">
                    <div>
                        <CardTitle>محصولات</CardTitle>
                        <CardDescription>تعرفه‌هایی که مشتری در ربات می‌خرد. مثل منوی ادمین ربات، تغییر نام، قیمت، حجم یا مدت روی سرویس‌های فروخته‌شده‌ی همین محصول هم ثبت می‌شود (و تمدیدشان با مقدار جدید است).</CardDescription>
                    </div>
                    <Button
                        size="sm"
                        disabled={!categories.data}
                        onClick={() => {
                            setEditing(null)
                            setOpen(true)
                        }}
                    >
                        <Plus className="h-4 w-4 ml-1" /> محصول جدید
                    </Button>
                </CardHeader>
                <CardContent className="space-y-3">
                    <div className="flex flex-wrap items-center gap-2">
                        <select className={selectClass + ' w-48'} value={catFilter} onChange={(e) => setCatFilter(e.target.value)}>
                            <option value="">همه دسته‌ها</option>
                            {categories.data?.map((c) => (
                                <option key={c.id} value={c.id}>
                                    {c.remark}
                                </option>
                            ))}
                        </select>
                        <span className="text-xs text-muted-foreground">{num(shown.length)} محصول</span>
                    </div>
                    {!products.data?.length ? (
                        <Empty text="محصولی تعریف نشده" />
                    ) : !shown.length ? (
                        <Empty text="محصولی در این دسته نیست" />
                    ) : (
                        <div className="overflow-x-auto">
                            <Table>
                                <TableHeader>
                                    <TableRow>
                                        <TableHead className="text-right">نام</TableHead>
                                        <TableHead className="text-right">سرور</TableHead>
                                        <TableHead className="text-right">حجم</TableHead>
                                        <TableHead className="text-right">مدت</TableHead>
                                        <TableHead className="text-right">قیمت</TableHead>
                                        <TableHead className="text-right">دسته</TableHead>
                                        <TableHead></TableHead>
                                    </TableRow>
                                </TableHeader>
                                <TableBody>
                                    {shown.map((p) => (
                                        <TableRow key={p.id}>
                                            <TableCell className="font-medium">{p.name_product}</TableCell>
                                            <TableCell>{p.Location === '/all' ? 'همه سرورها' : p.Location}</TableCell>
                                            <TableCell>{p.Volume_constraint} گیگ</TableCell>
                                            <TableCell>{p.Service_time} روز</TableCell>
                                            <TableCell>{money(p.price_product)}</TableCell>
                                            <TableCell>{catName(p.Category)}</TableCell>
                                            <TableCell className="whitespace-nowrap text-left">
                                                <Button
                                                    size="xs"
                                                    variant="ghost"
                                                    disabled={!categories.data}
                                                    onClick={() => {
                                                        setEditing(p)
                                                        setOpen(true)
                                                    }}
                                                >
                                                    <Edit2 className="h-4 w-4" />
                                                </Button>
                                                <Button
                                                    size="xs"
                                                    variant="ghost"
                                                    disabled={act.busy}
                                                    onClick={async () => {
                                                        if (!confirm(`«${p.name_product}» حذف شود؟`)) return
                                                        if (await act.run(() => api.del(`products/${p.id}`))) products.reload()
                                                    }}
                                                >
                                                    <Trash2 className="h-4 w-4 text-destructive" />
                                                </Button>
                                            </TableCell>
                                        </TableRow>
                                    ))}
                                </TableBody>
                            </Table>
                        </div>
                    )}
                </CardContent>
            </Card>

            <Card>
                <CardHeader>
                    <CardTitle>دسته‌بندی‌ها</CardTitle>
                    <CardDescription>وقتی «نمایش دسته‌بندی» در تنظیمات روشن باشد، مشتری اول دسته را انتخاب می‌کند.</CardDescription>
                </CardHeader>
                <CardContent className="space-y-3">
                    <div className="flex gap-2">
                        <Input value={newCat} onChange={(e) => setNewCat(e.target.value)} placeholder="نام دسته جدید" />
                        <Button
                            disabled={!newCat.trim() || act.busy}
                            onClick={async () => {
                                if (await act.run(() => api.post('categories', { name: newCat.trim() }))) {
                                    setNewCat('')
                                    categories.reload()
                                }
                            }}
                        >
                            <FolderPlus className="h-4 w-4 ml-1" /> افزودن
                        </Button>
                    </div>
                    <div className="flex flex-wrap gap-2">
                        {categories.data?.map((c) => (
                            <span key={c.id} className="inline-flex items-center gap-1 rounded-full border border-border px-3 py-1 text-sm">
                                <button
                                    className="hover:underline"
                                    onClick={async () => {
                                        const name = prompt('نام جدید دسته', c.remark)
                                        if (name && name.trim() && (await act.run(() => api.put(`categories/${c.id}`, { name: name.trim() })))) categories.reload()
                                    }}
                                >
                                    {c.remark}
                                </button>
                                <button
                                    aria-label="حذف"
                                    onClick={async () => {
                                        if (!confirm(`دسته «${c.remark}» حذف شود؟ محصولاتش بدون دسته می‌مانند.`)) return
                                        if (
                                            await act.run(async () => {
                                                // The bot deletes only the category row; a
                                                // product keeps the dead id and can no longer
                                                // be edited or shown in the shop. Clear them
                                                // first, then the promise above is true.
                                                const live = await api.get<BotProduct[]>('products')
                                                for (const p of live.filter((p) => p.Category === c.id)) {
                                                    await api.put(`products/${p.id}`, { category_id: '' })
                                                }
                                                await api.del(`categories/${c.id}`)
                                            })
                                        ) {
                                            categories.reload()
                                            products.reload()
                                        }
                                    }}
                                >
                                    <Trash2 className="h-3.5 w-3.5 text-destructive" />
                                </button>
                            </span>
                        ))}
                        {!categories.data?.length && <span className="text-sm text-muted-foreground">دسته‌ای نیست</span>}
                    </div>
                </CardContent>
            </Card>

            {/* The dialog needs the live category list: a product can only be
                saved inside one that exists, and the id it carries may be dead. */}
            {categories.data && (
                <ProductDialog
                    open={open}
                    product={editing}
                    panels={panels.data || []}
                    panelsReady={panels.data !== null}
                    categories={categories.data}
                    api={api}
                    onClose={() => setOpen(false)}
                    onSaved={() => {
                        setOpen(false)
                        products.reload()
                    }}
                    onCategoryAdded={() => categories.reload()}
                />
            )}
        </div>
    )
}

function ProductDialog({
    open,
    product,
    panels,
    panelsReady,
    categories,
    api,
    onClose,
    onSaved,
    onCategoryAdded,
}: {
    open: boolean
    product: BotProduct | null
    panels: BotPanel[]
    panelsReady: boolean
    categories: BotCategory[]
    api: BotAPI
    onClose: () => void
    onSaved: () => void
    onCategoryAdded: () => void
}) {
    // Only a category that exists right now can be saved. A product whose
    // category was deleted must be given a live one; otherwise the bot answers
    // "unknown category" and the product stays invisible in the shop.
    const liveCategory = (id: string | null) => (id && categories.some((c) => c.id === id) ? id : '')
    const initial = (): ProductForm =>
        product
            ? {
                  name: product.name_product,
                  location: product.Location,
                  volume: product.Volume_constraint,
                  days: product.Service_time,
                  price: product.price_product,
                  category_id: liveCategory(product.Category),
              }
            : { name: '', location: panels[0]?.name_panel || '/all', volume: '', days: '30', price: '', category_id: '' }
    const [form, setForm] = useState<ProductForm>(initial)
    const [key, setKey] = useState<string>('')
    const [newCat, setNewCat] = useState('')
    const act = useAction()
    const catAct = useAction()
    const k = `${open}-${product?.id ?? 'new'}`
    if (k !== key) {
        setKey(k)
        setForm(initial())
        act.setError(null)
        setNewCat('')
    }
    const set = (f: keyof ProductForm, v: string) => setForm((x) => ({ ...x, [f]: v }))
    const digits = (v: string) => v.replace(/[۰-۹]/g, (d) => String('۰۱۲۳۴۵۶۷۸۹'.indexOf(d))).replace(/[^\d]/g, '')

    const staleCategory = !!product && !!product.Category && !categories.some((c) => c.id === product.Category)
    const categoryChosen = categories.some((c) => c.id === form.category_id)
    const staleLocation =
        panelsReady && !!product && product.Location !== '/all' && !panels.some((p) => p.name_panel === product.Location)
    const locationChosen =
        !panelsReady || form.location === '/all' || panels.some((p) => p.name_panel === form.location)

    const save = async () => {
        if (!categoryChosen || !locationChosen) return
        const ok = await act.run(() =>
            product ? api.put(`products/${product.id}`, form) : api.post('products', form)
        )
        if (ok) onSaved()
    }

    return (
        <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
            <DialogContent dir="rtl">
                <DialogHeader className="pr-8 text-right">
                    <DialogTitle>{product ? 'ویرایش محصول' : 'محصول جدید'}</DialogTitle>
                </DialogHeader>
                <div className="space-y-3">
                    {/* The category comes first and is mandatory: a product only
                        exists inside one, and the shop can show the list by
                        category. */}
                    <Field label="دسته‌بندی" hint="اول دسته را انتخاب کنید؛ بدون دسته ذخیره ممکن نیست.">
                        {staleCategory && !categoryChosen && (
                            <p className="text-sm text-destructive">
                                دسته‌بندی قبلی این محصول در ربات حذف شده است؛ برای ذخیره یک دسته انتخاب کنید.
                            </p>
                        )}
                        {categories.length === 0 ? (
                            <div className="space-y-2">
                                <p className="text-sm text-destructive">هنوز دسته‌ای ساخته نشده؛ ابتدا یک دسته بسازید.</p>
                                <div className="flex gap-2">
                                    <Input value={newCat} onChange={(e) => setNewCat(e.target.value)} placeholder="نام دسته" />
                                    <Button
                                        disabled={!newCat.trim() || catAct.busy}
                                        onClick={async () => {
                                            if (await catAct.run(() => api.post('categories', { name: newCat.trim() }))) {
                                                setNewCat('')
                                                onCategoryAdded()
                                            }
                                        }}
                                    >
                                        <FolderPlus className="h-4 w-4 ml-1" /> ساخت دسته
                                    </Button>
                                </div>
                                <ErrorBox error={catAct.error} />
                            </div>
                        ) : (
                            <select className={selectClass} value={form.category_id} onChange={(e) => set('category_id', e.target.value)}>
                                <option value="" disabled>
                                    ابتدا دسته را انتخاب کنید
                                </option>
                                {categories.map((c) => (
                                    <option key={c.id} value={c.id}>
                                        {c.remark}
                                    </option>
                                ))}
                            </select>
                        )}
                    </Field>
                    <Field label="نام محصول">
                        <Input value={form.name} onChange={(e) => set('name', e.target.value)} placeholder="۳۰ گیگ یک ماهه" />
                    </Field>
                    <Field label="سرور">
                        {staleLocation && !locationChosen && (
                            <p className="text-sm text-destructive">
                                سرور قبلی این محصول در ربات حذف شده است؛ برای ذخیره یک سرور انتخاب کنید.
                            </p>
                        )}
                        <select className={selectClass} value={form.location} onChange={(e) => set('location', e.target.value)}>
                            <option value="/all">همه سرورها</option>
                            {!locationChosen && form.location && (
                                <option value={form.location} disabled>
                                    ⚠️ سرور حذف‌شده: {form.location}
                                </option>
                            )}
                            {panels.map((p) => (
                                <option key={p.id} value={p.name_panel}>
                                    {p.name_panel}
                                </option>
                            ))}
                        </select>
                    </Field>
                    <div className="grid grid-cols-3 gap-3">
                        <Field label="حجم (گیگ)">
                            <Input inputMode="numeric" dir="ltr" value={form.volume} onChange={(e) => set('volume', digits(e.target.value))} />
                        </Field>
                        <Field label="مدت (روز)">
                            <Input inputMode="numeric" dir="ltr" value={form.days} onChange={(e) => set('days', digits(e.target.value))} />
                        </Field>
                        <Field label="قیمت (تومان)">
                            <Input inputMode="numeric" dir="ltr" value={form.price} onChange={(e) => set('price', digits(e.target.value))} />
                        </Field>
                    </div>
                    <ErrorBox error={act.error} />
                    <div className="flex justify-end gap-2 pt-2">
                        <Button variant="outline" onClick={onClose}>
                            انصراف
                        </Button>
                        <Button
                            onClick={save}
                            disabled={
                                act.busy ||
                                !form.name ||
                                !form.volume ||
                                !form.days ||
                                !form.price ||
                                !categoryChosen ||
                                !locationChosen
                            }
                        >
                            {act.busy && <Spinner className="ml-2" />} ذخیره
                        </Button>
                    </div>
                </div>
            </DialogContent>
        </Dialog>
    )
}
