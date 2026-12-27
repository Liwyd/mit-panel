import { useEffect, useState } from 'react'
import { toast } from 'sonner'
import {
    ChevronDown,
    Plus,
    Edit2,
    Trash2,
    ToggleLeft,
    ToggleRight,
    Search,
    Unlink,
    UserPlus,
    BadgeCheck,
    UserMinus,
    Server,
    type LucideIcon,
} from 'lucide-react'
import { adminAPI, dashboardAPI, superadminResellerAPI } from '@/lib/api'
import { bytesToGB } from '@/lib/traffic-converter'
import { formatDate, cn, calculateRemainingDays } from '@/lib/utils'
import { AdminOutput, ResellerSummary } from '@/types'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import {
    Table,
    TableBody,
    TableCell,
    TableHead,
    TableHeader,
    TableRow,
} from '@/components/ui/table'
import {
    AlertDialog,
    AlertDialogAction,
    AlertDialogCancel,
    AlertDialogContent,
    AlertDialogDescription,
    AlertDialogHeader,
    AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { AdminFormDialog } from './components/AdminFormDialog'
import {
    AttachDialog,
    DetachDialog,
    ResellerPanelsDialog,
    RevokeDialog,
    TierBadge,
    type AdminTier,
    type PanelsTarget,
} from './components/ResellerTierDialogs'
import { PageLayout } from '@/components/PageLayout'

/** A reseller-tier button on an admin's row or card. */
interface TierAction {
    label: string
    icon: LucideIcon
    onClick: () => void
}

interface ExpandedRow {
    [key: string]: boolean
}

/** Badge text for an admin whose login the bot locked (see access_lock.py). */
function suspendedLabel(reason: string): string {
    if (reason === 'unpaid_invoice') return 'Suspended · unpaid invoice'
    if (reason === 'unpaid_debt') return 'Suspended · unpaid debt'
    return 'Suspended'
}

export function AdminsPage() {
    const [admins, setAdmins] = useState<AdminOutput[]>([])
    const [loading, setLoading] = useState(true)
    const [error, setError] = useState<string | null>(null)
    const [expandedRows, setExpandedRows] = useState<ExpandedRow>({})
    const [selectedAdmin, setSelectedAdmin] = useState<AdminOutput | null>(null)
    const [showAdminDialog, setShowAdminDialog] = useState(false)
    const [adminToDelete, setAdminToDelete] = useState<number | null>(null)
    const [searchQuery, setSearchQuery] = useState('')
    // The reseller («نماینده») tier: who is one and whose member each admin is.
    // Null until loaded, and after a failure: no badges and no tier buttons, so
    // a reseller is never offered as a plain admin.
    const [resellers, setResellers] = useState<ResellerSummary[] | null>(null)
    const [panelsTarget, setPanelsTarget] = useState<PanelsTarget | null>(null)
    const [revokeTarget, setRevokeTarget] = useState<{ reseller: ResellerSummary; parent: ResellerSummary | null } | null>(null)
    const [attachTarget, setAttachTarget] = useState<AdminOutput | null>(null)
    const [detachTarget, setDetachTarget] = useState<{ admin: AdminOutput; reseller: ResellerSummary } | null>(null)

    useEffect(() => {
        fetchAdmins()
    }, [])

    // The reseller this admin sits directly under. Deeper rows of a subtree
    // list name their own parent, so they are not mistaken for direct members.
    const parentOf = (adminId: number) =>
        resellers?.find((r) =>
            r.members.some(
                (m) => m.admin_id === adminId && (m.parent_id === undefined || m.parent_id === r.admin_id)
            )
        ) ?? null

    const tierActions = (admin: AdminOutput): { tier?: AdminTier; actions: TierAction[] } => {
        if (!resellers) return { actions: [] }
        const own = resellers.find((r) => r.admin_id === admin.id)
        const parent = own?.parent_id
            ? (resellers.find((r) => r.admin_id === own.parent_id) ?? null)
            : parentOf(admin.id)
        const tier: AdminTier = own
            ? { kind: 'reseller', reseller: own, parent }
            : parent
              ? { kind: 'member', reseller: parent }
              : { kind: 'plain' }
        const actions: TierAction[] = []
        const target = { adminId: admin.id, username: admin.username, parent, ownPanel: admin.panel }
        // A reseller must stay under its current parent when its tier is
        // revoked. Detaching is for ordinary member admins only.
        if (parent && !own) {
            actions.push({ label: 'جداکردن از نماینده', icon: Unlink, onClick: () => setDetachTarget({ admin, reseller: parent }) })
        } else if (!own && resellers.length > 0) {
            actions.push({ label: 'افزودن به نماینده…', icon: UserPlus, onClick: () => setAttachTarget(admin) })
        }
        if (own) {
            actions.push({ label: 'پنل‌های نماینده', icon: Server, onClick: () => setPanelsTarget({ ...target, reseller: own }) })
            actions.push({ label: 'لغو نمایندگی', icon: UserMinus, onClick: () => setRevokeTarget({ reseller: own, parent }) })
        } else {
            actions.push({ label: 'تبدیل به نماینده', icon: BadgeCheck, onClick: () => setPanelsTarget(target) })
        }
        return { tier, actions }
    }

    const fetchAdmins = async () => {
        try {
            setLoading(true)
            const data = await dashboardAPI.getAdmins()
            setAdmins(data)
            setError(null)
            superadminResellerAPI.list().then(setResellers).catch(() => setResellers(null))
        } catch (err: any) {
            console.error('Failed to fetch admins:', err)
            setError(err?.message || 'Failed to fetch admins')
        } finally {
            setLoading(false)
        }
    }

    const handleDeleteAdmin = async () => {
        if (!adminToDelete) return

        try {
            await adminAPI.deleteAdmin(adminToDelete)
            setAdminToDelete(null)
            fetchAdmins()
        } catch (err: any) {
            console.error('Failed to delete admin:', err)
            toast.error(err?.message || 'Failed to delete admin')
        }
    }

    const handleToggleStatus = async (adminId: number) => {
        try {
            await adminAPI.toggleAdminStatus(adminId)
            fetchAdmins()
        } catch (err: any) {
            console.error('Failed to toggle admin status:', err)
            toast.error(err?.message || 'Failed to toggle admin status')
        }
    }

    if (loading) {
        return (
            <div className="flex items-center justify-center min-h-full">
                <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-primary"></div>
            </div>
        )
    }

    // One box across every panel: username, panel name or Telegram ID.
    const query = searchQuery.trim().toLowerCase()
    const filteredAdmins = query
        ? admins.filter((admin) =>
              [admin.username, admin.panel, admin.telegram_id?.toString()].some((field) =>
                  field?.toLowerCase().includes(query)
              )
          )
        : admins

    return (
        <PageLayout
            header={
                <div className="p-4 md:p-6 pb-0">
                    {/* Page Title */}
                    <div>
                        <h1 className="text-2xl md:text-3xl font-bold tracking-tight">Admins Management</h1>
                        <p className="text-muted-foreground">Manage admin accounts for panels</p>
                    </div>
                    <div className="mt-4">
                        <Button
                            size="sm"
                            onClick={() => {
                                setSelectedAdmin(null)
                                setShowAdminDialog(true)
                            }}
                        >
                            <Plus className="h-4 w-4 mr-2" />
                            Add Admin
                        </Button>
                    </div>
                </div>
            }
        >
            <div className="space-y-6 p-4 md:p-6 max-w-full overflow-x-hidden">
            {/* Error Message */}
            {error && (
                <div className="rounded-md bg-destructive/10 p-4 text-sm text-destructive border border-destructive/20">
                    {error}
                </div>
            )}

            {/* Admins Table */}
            <Card>
                {/* Wrapped so spacing is set here: CardHeader already ships
                    space-y-1.5, and stacking another gap utility on top of it
                    just adds the two together. */}
                <CardHeader>
                    <div className="space-y-3">
                        <div>
                            <CardTitle>Admins</CardTitle>
                            <CardDescription>
                                {searchQuery
                                    ? `${filteredAdmins.length} of ${admins.length} admin${admins.length !== 1 ? 's' : ''}`
                                    : `${admins.length} admin${admins.length !== 1 ? 's' : ''} total`}
                            </CardDescription>
                        </div>
                        <div className="relative">
                            <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                            <Input
                                type="text"
                                placeholder="Search admins by username, panel or Telegram ID..."
                                value={searchQuery}
                                onChange={(e) => setSearchQuery(e.target.value)}
                                className="pl-10"
                            />
                        </div>
                    </div>
                </CardHeader>

                <CardContent>
                    {filteredAdmins.length === 0 ? (
                        <div className="text-center py-8">
                            <p className="text-muted-foreground">
                                {searchQuery ? 'No admins match your search' : 'No admins yet'}
                            </p>
                        </div>
                    ) : (
                        <>
                            {/* Mobile View - Cards */}
                            <div className="md:hidden space-y-3">
                                {filteredAdmins.map((admin) => (
                                    <MobileAdminCard
                                        key={admin.id}
                                        admin={admin}
                                        isExpanded={expandedRows[admin.id.toString()] || false}
                                        onToggle={() => {
                                            setExpandedRows(prev => ({
                                                ...prev,
                                                [admin.id.toString()]: !prev[admin.id.toString()],
                                            }))
                                        }}
                                        onEdit={() => {
                                            setSelectedAdmin(admin)
                                            setShowAdminDialog(true)
                                        }}
                                        onDelete={() => setAdminToDelete(admin.id)}
                                        onToggleStatus={() => handleToggleStatus(admin.id)}
                                        {...tierActions(admin)}
                                    />
                                ))}
                            </div>

                            {/* Desktop View - Table */}
                            <div className="hidden md:block overflow-x-auto">
                                <Table>
                                    <TableHeader>
                                        <TableRow>
                                            <TableHead className="w-12"></TableHead>
                                            <TableHead>Username</TableHead>
                                            <TableHead>Panel</TableHead>
                                            <TableHead>Traffic</TableHead>
                                            <TableHead>Expiry</TableHead>
                                            <TableHead>Status</TableHead>
                                            <TableHead className="text-right">Actions</TableHead>
                                        </TableRow>
                                    </TableHeader>
                                    <TableBody>
                                        {filteredAdmins.map((admin) => (
                                            <AdminDetailsRow
                                                key={admin.id}
                                                admin={admin}
                                                isExpanded={expandedRows[admin.id.toString()] || false}
                                                onToggle={() => {
                                                    setExpandedRows(prev => ({
                                                        ...prev,
                                                        [admin.id.toString()]: !prev[admin.id.toString()],
                                                    }))
                                                }}
                                                onEdit={() => {
                                                    setSelectedAdmin(admin)
                                                    setShowAdminDialog(true)
                                                }}
                                                onDelete={() => setAdminToDelete(admin.id)}
                                                onToggleStatus={() => handleToggleStatus(admin.id)}
                                                {...tierActions(admin)}
                                            />
                                        ))}
                                    </TableBody>
                                </Table>
                            </div>
                        </>
                    )}
                </CardContent>
            </Card>

            {/* Admin Form Dialog */}
            <AdminFormDialog
                isOpen={showAdminDialog}
                onClose={() => {
                    setShowAdminDialog(false)
                    setSelectedAdmin(null)
                }}
                onSuccess={() => {
                    fetchAdmins()
                    setShowAdminDialog(false)
                    setSelectedAdmin(null)
                }}
                admin={selectedAdmin}
            />

            <AttachDialog
                admin={attachTarget}
                resellers={resellers ?? []}
                onClose={() => setAttachTarget(null)}
                onDone={() => {
                    fetchAdmins()
                }}
            />
            <DetachDialog
                target={detachTarget}
                onClose={() => setDetachTarget(null)}
                onDone={() => {
                    fetchAdmins()
                }}
            />

            <ResellerPanelsDialog target={panelsTarget} onClose={() => setPanelsTarget(null)} onDone={fetchAdmins} />
            <RevokeDialog target={revokeTarget} onClose={() => setRevokeTarget(null)} onDone={fetchAdmins} />

            {/* Delete Confirmation Dialog */}
            <AlertDialog open={!!adminToDelete} onOpenChange={() => adminToDelete && setAdminToDelete(null)}>
                <AlertDialogContent>
                    <AlertDialogHeader>
                        <AlertDialogTitle>Delete Admin</AlertDialogTitle>
                        <AlertDialogDescription>
                            Are you sure you want to delete this admin account? This action cannot be undone.
                        </AlertDialogDescription>
                    </AlertDialogHeader>
                    <div className="flex justify-end gap-3">
                        <AlertDialogCancel>Cancel</AlertDialogCancel>
                        <AlertDialogAction onClick={handleDeleteAdmin} className="bg-destructive">
                            Delete
                        </AlertDialogAction>
                    </div>
                </AlertDialogContent>
            </AlertDialog>
        </div>
        </PageLayout>
    )
}

interface AdminDetailsRowProps {
    admin: AdminOutput
    isExpanded: boolean
    onToggle: () => void
    onEdit: () => void
    onDelete: () => void
    onToggleStatus: () => void
    /** Where the admin stands in the reseller tier; absent until it has loaded. */
    tier?: AdminTier
    /** The reseller-tier buttons for this admin. */
    actions: TierAction[]
}

function AdminDetailsRow({
    admin,
    isExpanded,
    onToggle,
    onEdit,
    onDelete,
    onToggleStatus,
    tier,
    actions,
}: AdminDetailsRowProps) {
    const remainingDays = calculateRemainingDays(admin.expiry_date)

    return (
        <>
            <TableRow>
                <TableCell>
                    <button
                        onClick={onToggle}
                        className="p-1 hover:bg-muted rounded"
                    >
                        <ChevronDown
                            className={cn(
                                'h-4 w-4 transition-transform',
                                isExpanded && 'transform rotate-180'
                            )}
                        />
                    </button>
                </TableCell>
                <TableCell className="font-mono text-sm font-semibold">
                    {admin.username}
                    {tier && <TierBadge tier={tier} className="ml-2 align-middle font-sans" />}
                </TableCell>
                <TableCell className="text-sm">{admin.panel}</TableCell>
                <TableCell>
                    <div className="text-sm font-medium">
                        {admin.initial_traffic !== undefined
                            ? `${bytesToGB(admin.traffic).toFixed(2)} / ${bytesToGB(admin.initial_traffic).toFixed(2)} GB`
                            : `${bytesToGB(admin.traffic).toFixed(2)} GB`}
                    </div>
                </TableCell>
                <TableCell>
                    {admin.expiry_date ? (
                        <div className="text-sm">
                            {formatDate(admin.expiry_date)}
                            {remainingDays !== null && (
                                <Badge className="ml-2" variant={remainingDays < 30 ? 'destructive' : 'default'}>
                                    {remainingDays} days
                                </Badge>
                            )}
                        </div>
                    ) : (
                        'No expiry'
                    )}
                </TableCell>
                <TableCell>
                    <Badge variant={admin.is_active ? 'default' : 'destructive'}>
                        {admin.is_active ? 'Active' : 'Inactive'}
                    </Badge>
                    {admin.metered && (
                        <Badge className="ml-2" variant="secondary">
                            Usage-billed
                        </Badge>
                    )}
                    {admin.suspended_reason && (
                        <Badge className="ml-2" variant="destructive">
                            {suspendedLabel(admin.suspended_reason)}
                        </Badge>
                    )}
                </TableCell>
                <TableCell className="text-right space-x-2">
                    {actions.map(({ label, icon: Icon, onClick }) => (
                        <Button key={label} size="sm" variant="ghost" onClick={onClick} title={label} aria-label={label}>
                            <Icon className="h-4 w-4" />
                        </Button>
                    ))}
                    <Button size="sm" variant="ghost" onClick={onToggleStatus}>
                        {admin.is_active ? (
                            <ToggleRight className="h-4 w-4 text-green-600" />
                        ) : (
                            <ToggleLeft className="h-4 w-4 text-muted-foreground" />
                        )}
                    </Button>
                    <Button size="sm" variant="ghost" onClick={onEdit}>
                        <Edit2 className="h-4 w-4" />
                    </Button>
                    <Button size="sm" variant="ghost" onClick={onDelete}>
                        <Trash2 className="h-4 w-4 text-destructive" />
                    </Button>
                </TableCell>
            </TableRow>

            {isExpanded && (
                <TableRow className="bg-muted/30">
                    <TableCell colSpan={7}>
                        <div className="py-4 space-y-3">
                            <div className="grid grid-cols-2 md:grid-cols-4 gap-4 text-sm">
                                <div>
                                    <p className="text-muted-foreground">Inbound ID</p>
                                    <p className="font-mono font-semibold">{admin.inbound_id || 'N/A'}</p>
                                </div>
                                <div>
                                    <p className="text-muted-foreground">Update Return Traffic</p>
                                    <p className="font-mono font-semibold">{admin.update_return_traffic ? 'Yes' : 'No'}</p>
                                </div>
                                <div>
                                    <p className="text-muted-foreground">Delete Return Traffic</p>
                                    <p className="font-mono font-semibold">{admin.delete_return_traffic ? 'Yes' : 'No'}</p>
                                </div>
                            </div>
                        </div>
                    </TableCell>
                </TableRow>
            )}
        </>
    )
}

// Mobile Admin Card Component
function MobileAdminCard({
    admin,
    isExpanded,
    onToggle,
    onEdit,
    onDelete,
    onToggleStatus,
    tier,
    actions,
}: AdminDetailsRowProps) {
    const remainingDays = calculateRemainingDays(admin.expiry_date)

    return (
        <div className="border rounded-lg overflow-hidden">
            {/* Compact View */}
            <button
                onClick={onToggle}
                className="w-full p-3 flex items-center gap-3 hover:bg-muted/50 transition-colors text-left"
            >
                <div className="flex-1 min-w-0">
                    <span className="font-medium text-sm truncate block">{admin.username}</span>
                    {tier && tier.kind !== 'plain' && <TierBadge tier={tier} className="mt-1" />}
                    <div className="flex items-center gap-2 mt-1">
                        <span className="text-xs text-muted-foreground">{admin.panel}</span>
                        <span className="text-xs text-muted-foreground">•</span>
                        <span className="text-xs text-muted-foreground">
                            {admin.initial_traffic !== undefined
                                ? `${bytesToGB(admin.traffic).toFixed(1)} / ${bytesToGB(admin.initial_traffic).toFixed(1)} GB`
                                : `${bytesToGB(admin.traffic).toFixed(1)} GB`}
                        </span>
                    </div>
                </div>
                <div className="flex flex-col items-end gap-1 shrink-0">
                    <Badge variant={admin.is_active ? 'default' : 'destructive'} className="text-xs">
                        {admin.is_active ? 'Active' : 'Inactive'}
                    </Badge>
                    {admin.metered && (
                        <Badge variant="secondary" className="text-xs">
                            Usage-billed
                        </Badge>
                    )}
                    {admin.suspended_reason && (
                        <Badge variant="destructive" className="text-xs">
                            {suspendedLabel(admin.suspended_reason)}
                        </Badge>
                    )}
                    <ChevronDown
                        className={cn(
                            'h-4 w-4 text-muted-foreground transition-transform',
                            isExpanded && 'transform rotate-180'
                        )}
                    />
                </div>
            </button>

            {/* Expanded View */}
            {isExpanded && (
                <div className="border-t p-3 space-y-3 bg-muted/30">
                    <div className="grid grid-cols-2 gap-3 text-sm">
                        <div>
                            <p className="text-xs text-muted-foreground">Traffic</p>
                            <p className="font-mono font-medium">
                                {admin.initial_traffic !== undefined
                                    ? `${bytesToGB(admin.traffic).toFixed(2)} / ${bytesToGB(admin.initial_traffic).toFixed(2)} GB`
                                    : `${bytesToGB(admin.traffic).toFixed(2)} GB`}
                            </p>
                        </div>
                        <div>
                            <p className="text-xs text-muted-foreground">Expiry</p>
                            {admin.expiry_date ? (
                                <div>
                                    <p className="font-medium">{formatDate(admin.expiry_date)}</p>
                                    {remainingDays !== null && (
                                        <span className={cn(
                                            'text-xs',
                                            remainingDays < 30 ? 'text-destructive' : 'text-muted-foreground'
                                        )}>
                                            {remainingDays} days left
                                        </span>
                                    )}
                                </div>
                            ) : (
                                <span className="text-muted-foreground">No expiry</span>
                            )}
                        </div>
                        <div>
                            <p className="text-xs text-muted-foreground">Inbound ID</p>
                            <p className="font-mono font-medium">{admin.inbound_id || 'N/A'}</p>
                        </div>
                        <div>
                            <p className="text-xs text-muted-foreground">Update Return Traffic</p>
                            <p className="font-medium">{admin.update_return_traffic ? 'Yes' : 'No'}</p>
                        </div>
                        <div>
                            <p className="text-xs text-muted-foreground">Delete Return Traffic</p>
                            <p className="font-medium">{admin.delete_return_traffic ? 'Yes' : 'No'}</p>
                        </div>
                    </div>

                    <div className="flex flex-wrap gap-2 pt-1">
                        {actions.map(({ label, icon: Icon, onClick }) => (
                            <Button
                                key={label}
                                size="sm"
                                variant="outline"
                                className="w-full"
                                onClick={(e) => {
                                    e.stopPropagation()
                                    onClick()
                                }}
                            >
                                <Icon className="h-3 w-3 mr-1" />
                                {label}
                            </Button>
                        ))}
                        <Button
                            size="sm"
                            variant="outline"
                            className="flex-1 min-w-[70px]"
                            onClick={(e) => {
                                e.stopPropagation()
                                onToggleStatus()
                            }}
                        >
                            {admin.is_active ? (
                                <ToggleRight className="h-3 w-3 mr-1 text-green-600" />
                            ) : (
                                <ToggleLeft className="h-3 w-3 mr-1" />
                            )}
                            {admin.is_active ? 'Disable' : 'Enable'}
                        </Button>
                        <Button
                            size="sm"
                            variant="outline"
                            className="flex-1 min-w-[70px]"
                            onClick={(e) => {
                                e.stopPropagation()
                                onEdit()
                            }}
                        >
                            <Edit2 className="h-3 w-3 mr-1" />
                            Edit
                        </Button>
                        <Button
                            size="sm"
                            variant="destructive"
                            className="flex-1 min-w-[70px]"
                            onClick={(e) => {
                                e.stopPropagation()
                                onDelete()
                            }}
                        >
                            <Trash2 className="h-3 w-3 mr-1" />
                            Delete
                        </Button>
                    </div>
                </div>
            )}
        </div>
    )
}
