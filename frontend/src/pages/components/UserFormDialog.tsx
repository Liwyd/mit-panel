import { useEffect, useState, type ReactNode } from 'react'
import { useForm, useWatch } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { userSchema, UserFormData, ClientsOutput } from '@/types'
import { userAPI } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from '@/components/ui/dialog'
import { AlertCircle, Loader2, Shuffle } from 'lucide-react'
import { cn } from '@/lib/utils'

interface UserFormDialogProps {
    isOpen: boolean
    onClose: () => void
    onSuccess: () => void
    user?: ClientsOutput | null
    existingUsernames?: string[]
    /** The admin's panel software; «validity from first connection» is a Marzban feature. */
    panelType?: string
}

type StartMode = 'now' | 'first'

const START_OPTIONS: { value: StartMode; label: string }[] = [
    { value: 'now', label: 'از همین حالا' },
    { value: 'first', label: 'از اولین اتصال' },
]

// One labelled field: label, the control, then the error and the hint, with
// the same spacing everywhere so the three groups of the form line up.
function Field({
    id,
    label,
    error,
    hint,
    children,
}: {
    id?: string
    label: string
    error?: string
    hint?: ReactNode
    children: ReactNode
}) {
    return (
        <div className="space-y-2">
            <Label htmlFor={id}>{label}</Label>
            {children}
            {error && <p className="text-sm text-destructive">{error}</p>}
            {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
        </div>
    )
}

// A two-option segmented control built on native radios: keyboard and screen
// reader behaviour come with the inputs, the look comes from `peer` styles.
function StartModeControl({
    value,
    onChange,
    disabled,
}: {
    value: StartMode
    onChange: (value: StartMode) => void
    disabled: boolean
}) {
    return (
        <div
            role="radiogroup"
            aria-labelledby="startModeLabel"
            dir="rtl"
            className="grid grid-cols-2 gap-1 rounded-xl border border-border/70 bg-muted/50 p-1"
        >
            {START_OPTIONS.map((option) => (
                <label key={option.value} className="relative block">
                    <input
                        type="radio"
                        name="startMode"
                        value={option.value}
                        checked={value === option.value}
                        disabled={disabled}
                        onChange={() => onChange(option.value)}
                        className="peer sr-only"
                    />
                    <span
                        className={cn(
                            'flex h-9 cursor-pointer items-center justify-center rounded-lg px-3 text-sm font-medium text-muted-foreground transition-colors duration-200',
                            'hover:text-foreground',
                            'peer-checked:bg-card peer-checked:text-foreground peer-checked:shadow-sm peer-checked:ring-1 peer-checked:ring-border/60',
                            'peer-focus-visible:ring-2 peer-focus-visible:ring-ring',
                            'peer-disabled:cursor-not-allowed peer-disabled:opacity-50 peer-disabled:hover:text-muted-foreground',
                        )}
                    >
                        {option.label}
                    </span>
                </label>
            ))}
        </div>
    )
}

// Random username: 5 to 7 English digits, avoiding names already in use.
function generateRandomUsername(taken: Set<string>): string {
    for (let attempt = 0; attempt < 50; attempt++) {
        const length = 5 + Math.floor(Math.random() * 3) // 5, 6 or 7
        const bytes = crypto.getRandomValues(new Uint8Array(length))
        let name = ''
        for (const b of bytes) {
            name += String(b % 10)
        }
        if (!taken.has(name)) {
            return name
        }
    }
    // Fell through 50 collisions: widen to the longest allowed length.
    const bytes = crypto.getRandomValues(new Uint8Array(7))
    let name = ''
    for (const b of bytes) {
        name += String(b % 10)
    }
    return name
}

export function UserFormDialog({ isOpen, onClose, onSuccess, user, existingUsernames = [], panelType }: UserFormDialogProps): JSX.Element {
    const [serverError, setServerError] = useState<string | null>(null)
    const [startMode, setStartMode] = useState<StartMode>('now')
    // Expiry as it stands on the server, kept so an edit that doesn't touch the
    // days field re-sends the exact same timestamp instead of a rounded date.
    const [originalExpiry, setOriginalExpiry] = useState<{ days: number; unix: number } | null>(null)

    const {
        register,
        handleSubmit,
        formState: { errors, isSubmitting },
        reset,
        setValue,
        control,
    } = useForm<UserFormData>({
        resolver: zodResolver(userSchema),
        defaultValues: {
            email: '',
            totalGb: 1,
            expiryDatetime: null,
        },
    })

    useEffect(() => {
        setStartMode('now')
        if (user) {
            setValue('email', user.username)
            setValue('totalGb', user.data_limit / (1024 ** 3))
            if (user.on_hold) {
                // Waiting for its first connection: there is no expiry date yet,
                // only the number of days that will start counting then.
                setValue('expiryDatetime', user.on_hold_days ?? null)
                setOriginalExpiry(null)
            } else if (user.expiry_date_unix) {
                const exp = new Date(user.expiry_date_unix)
                const today = new Date()
                today.setHours(0, 0, 0, 0)
                const diffMs = exp.getTime() - today.getTime()
                const diffDays = Math.ceil(diffMs / (1000 * 60 * 60 * 24))
                const days = diffDays > 0 ? diffDays : 0
                setValue('expiryDatetime', days)
                setOriginalExpiry({ days, unix: user.expiry_date_unix })
            } else {
                setOriginalExpiry(null)
            }
        } else {
            reset()
            setOriginalExpiry(null)
        }
    }, [user, isOpen, setValue, reset])

    // «Validity from first connection» exists on Marzban only. It is chosen when
    // a user is created; an already-active user can't be switched to it, and a
    // user that is waiting for its first connection stays that way.
    const isEditingHold = !!user?.on_hold
    const offersStartMode = panelType === 'marzban' && (!user || isEditingHold)
    const watchedDays = useWatch({ control, name: 'expiryDatetime' })
    const days = typeof watchedDays === 'number' && Number.isFinite(watchedDays) ? Math.floor(watchedDays) : 0
    const startsOnConnect = offersStartMode && (isEditingHold || (days > 0 && startMode === 'first'))

    const handleRandomUsername = () => {
        const taken = new Set(existingUsernames)
        setValue('email', generateRandomUsername(taken), { shouldValidate: true })
    }

    const onSubmit = async (data: UserFormData) => {
        setServerError(null)

        try {
            // Convert expiry days (number) to date string YYYY-MM-DD for backend
            let expiryForSubmit: string | number | null | undefined = null
            if (startsOnConnect || data.expiryDatetime === null || data.expiryDatetime === undefined || data.expiryDatetime === '') {
                // On hold there is no date: the days travel on their own.
                expiryForSubmit = null
            } else if (
                originalExpiry !== null &&
                typeof data.expiryDatetime === 'number' &&
                data.expiryDatetime === originalExpiry.days
            ) {
                // Days field untouched - resend the stored timestamp verbatim so
                // editing something else never shortens the subscription.
                expiryForSubmit = originalExpiry.unix
            } else if (typeof data.expiryDatetime === 'number') {
                const d = new Date()
                d.setHours(0, 0, 0, 0)
                d.setDate(d.getDate() + Math.max(0, Math.floor(data.expiryDatetime)))
                const year = d.getFullYear()
                const month = String(d.getMonth() + 1).padStart(2, '0')
                const day = String(d.getDate()).padStart(2, '0')
                expiryForSubmit = `${year}-${month}-${day}`
            } else {
                expiryForSubmit = String(data.expiryDatetime)
            }

            if (user?.uuid || user?.username || user?.id) {
                await userAPI.updateUser(
                    user.uuid || user.username || '0',
                    data.email,
                    data.totalGb,
                    expiryForSubmit,
                    user.sub_id || '',
                    user.status,
                    user.flow || '',
                    user.id?.toString(),
                    isEditingHold && days > 0 && days !== user.on_hold_days ? days : null
                )
            } else {
                // Create
                await userAPI.createUser(
                    data.email,
                    data.totalGb,
                    expiryForSubmit,
                    startsOnConnect ? days : null
                )
            }

            onSuccess()
        } catch (error: any) {
            console.error('Form submission error:', error)
            setServerError(error?.message || 'Operation failed')
        }
    }

    return (
        <Dialog open={isOpen} onOpenChange={onClose}>
            <DialogContent>
                <DialogHeader>
                    <DialogTitle>{user ? 'Edit User' : 'Create New User'}</DialogTitle>
                    <DialogDescription>
                        {user ? 'Update user information' : 'Add a new user to the system'}
                    </DialogDescription>
                </DialogHeader>

                <form onSubmit={handleSubmit(onSubmit)} className="space-y-5">
                    {serverError && (
                        <div className="flex items-gap-2 rounded-md bg-destructive/10 p-3 text-sm text-destructive border border-destructive/20">
                            <AlertCircle className="h-4 w-4 mr-2 flex-shrink-0 mt-0.5" />
                            <p>{serverError}</p>
                        </div>
                    )}

                    {/* Username */}
                    <Field id="email" label="Username/Email *" error={errors.email?.message}>
                        <div className="flex gap-2">
                            <Input
                                id="email"
                                type="text"
                                placeholder="username or email"
                                disabled={isSubmitting || !!user}
                                className="flex-1"
                                {...register('email')}
                            />
                            {!user && (
                                <Button
                                    type="button"
                                    variant="outline"
                                    className="h-11"
                                    onClick={handleRandomUsername}
                                    disabled={isSubmitting}
                                    title="Generate a random 5-7 digit username"
                                >
                                    <Shuffle className="h-4 w-4 mr-2" />
                                    Random
                                </Button>
                            )}
                        </div>
                    </Field>

                    {/* Volume */}
                    <Field id="totalGb" label="Traffic (GB) *" error={errors.totalGb?.message} hint="Minimum 0.1 GB">
                        <Input
                            id="totalGb"
                            type="number"
                            step="0.1"
                            min="0.1"
                            placeholder="1.0"
                            disabled={isSubmitting}
                            {...register('totalGb', { valueAsNumber: true })}
                        />
                    </Field>

                    {/* Validity */}
                    <div className="space-y-3">
                        <Field
                            id="expiryDatetime"
                            label="Expiry (days)"
                            error={errors.expiryDatetime?.message}
                            hint={isEditingHold ? 'Counts from the first connection' : 'Optional - Leave empty for no expiry'}
                        >
                            <Input
                                id="expiryDatetime"
                                type="number"
                                min={0}
                                step={1}
                                placeholder="Enter number of days (e.g. 10)"
                                disabled={isSubmitting}
                                {...register('expiryDatetime', { valueAsNumber: true })}
                            />
                        </Field>
                        {offersStartMode && (
                            <div className="space-y-2">
                                <Label id="startModeLabel">Validity starts</Label>
                                <StartModeControl
                                    value={isEditingHold ? 'first' : days > 0 ? startMode : 'now'}
                                    onChange={setStartMode}
                                    disabled={isSubmitting || isEditingHold || days <= 0}
                                />
                                {startsOnConnect && !isEditingHold && (
                                    <p dir="rtl" className="text-xs text-muted-foreground">
                                        {days} روز اعتبار از لحظهٔ اولین اتصال کاربر شروع می‌شود. اگر تا ۶۰ روز وصل نشود، کاربر حذف و حجمش برگردانده می‌شود.
                                    </p>
                                )}
                            </div>
                        )}
                    </div>
                </form>

                <DialogFooter className="gap-2 sm:gap-0">
                    <Button variant="outline" onClick={onClose} disabled={isSubmitting}>
                        Cancel
                    </Button>
                    <Button onClick={handleSubmit(onSubmit)} disabled={isSubmitting}>
                        {isSubmitting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                        {isSubmitting ? 'Saving...' : user ? 'Update User' : 'Create User'}
                    </Button>
                </DialogFooter>
            </DialogContent>
        </Dialog>
    )
}
